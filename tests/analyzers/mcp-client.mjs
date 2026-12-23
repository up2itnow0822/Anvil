import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdir, mkdtemp, realpath, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, isAbsolute, join } from "node:path";
import { createInterface } from "node:readline";
import {
	Client,
	StreamableHTTPClientTransport,
} from "@modelcontextprotocol/client";
import { StdioClientTransport } from "@modelcontextprotocol/client/stdio";
import Ajv2020 from "ajv/dist/2020.js";

const TOOL_NAMES = [
	"anvil_doctor",
	"anvil_map",
	"anvil_market",
	"anvil_quality",
	"anvil_security",
	"anvil_ship",
	"anvil_state",
	"anvil_uat",
];
const FILE_COUNT = 64;
const RESPONSE_LIMIT = 5800;
const TIMEOUT_MS = 10_000;
const LEGACY_VERSION = "2025-11-25";
const MODERN_VERSION = "2026-07-28";
const TEST_TOKEN = "anvil-loopback-fixture";
const MODES = [
	{ name: "default", era: "legacy" },
	{
		name: "legacy",
		era: "legacy",
		options: { versionNegotiation: { mode: "legacy" } },
	},
	{
		name: "auto",
		era: "modern",
		options: { versionNegotiation: { mode: "auto" } },
	},
	{
		name: "current-only-auto",
		era: "modern",
		options: {
			versionNegotiation: { mode: "auto" },
			supportedProtocolVersions: [MODERN_VERSION],
		},
	},
	{
		name: `pinned-${MODERN_VERSION}`,
		era: "modern",
		options: { versionNegotiation: { mode: { pin: MODERN_VERSION } } },
	},
];

function waitForHttpAddress(server) {
	const lines = createInterface({ input: server.stderr });
	const deadline = AbortSignal.timeout(TIMEOUT_MS);
	let lastLine = "";

	return new Promise((resolve, reject) => {
		server.once("error", reject);
		lines.on("line", (line) => {
			lastLine = line;
			const address = line.match(
				/^Anvil Streamable HTTP MCP listening on (http:\/\/127\.0\.0\.1:\d+\/mcp)$/,
			);
			if (address) resolve(new URL(address[1]));
		});
		lines.once("close", () =>
			reject(
				new Error(`Anvil HTTP server closed before readiness. ${lastLine}`),
			),
		);
		deadline.addEventListener(
			"abort",
			() =>
				reject(new Error(`Anvil HTTP server readiness timed out. ${lastLine}`)),
			{ once: true },
		);
	}).finally(() => {
		lines.close();
		server.stderr.resume();
	});
}

async function closeHttpServer(server, closed) {
	server.kill("SIGINT");
	const deadline = AbortSignal.timeout(TIMEOUT_MS);
	const kill = () => server.kill("SIGKILL");
	deadline.addEventListener("abort", kill, { once: true });
	try {
		await closed;
		assert.ok(!deadline.aborted, "Anvil HTTP server required forced shutdown");
	} finally {
		deadline.removeEventListener("abort", kill);
	}
}

async function makeProject(project) {
	const modules = Array.from(
		{ length: FILE_COUNT },
		(_, index) => `fixture_module_${String(index).padStart(2, "0")}`,
	);
	await Promise.all(
		modules.map((module, index) => {
			const dependency = modules[(index + 1) % modules.length];
			const source = `import ${dependency}\n\n\ndef describe_${module}():\n    return "${module}"\n`;
			return writeFile(join(project, `${module}.py`), source);
		}),
	);
	return modules.map((module) => `${module}.py`);
}

async function callTool(client, name, args) {
	const result = await client.callTool(
		{ name, arguments: args },
		{ timeout: TIMEOUT_MS },
	);
	assert.equal(
		result.isError,
		false,
		`${name} failed: ${JSON.stringify(result.content)}`,
	);
	assert.equal(result.content.length, 1);
	const [{ type, text }] = result.content;
	assert.equal(type, "text");
	assert.ok(
		text.length <= RESPONSE_LIMIT,
		`${name} inner text exceeds ${RESPONSE_LIMIT} characters`,
	);
	const payload = JSON.parse(text);
	assert.deepEqual(
		result.structuredContent,
		payload,
		`${name} text and structured content disagree`,
	);
	return payload;
}

async function readMap(client, project, expectedFiles) {
	const preview = await callTool(client, "anvil_map", {
		cwd: project,
		max_files: FILE_COUNT,
	});
	assert.equal(preview.status, "ok");
	assert.equal(
		typeof preview.result_id,
		"string",
		"Oversized map did not include a result ID",
	);
	assert.match(preview.result_id, /^[a-f0-9]{32}$/);

	const chunks = [];
	let offset = 0;
	let totalBytes;
	do {
		const page = await callTool(client, "anvil_state", {
			action: "result_read",
			result_id: preview.result_id,
			offset,
		});
		assert.equal(page.status, "ok");
		assert.equal(page.offset, offset);
		assert.ok(
			typeof page.chunk === "string" && /^[\x20-\x7e\n]+$/.test(page.chunk),
			"Expected a nonempty ASCII chunk",
		);
		assert.ok(
			Number.isSafeInteger(page.total_bytes) &&
				page.total_bytes > RESPONSE_LIMIT,
		);
		totalBytes ??= page.total_bytes;
		assert.equal(page.total_bytes, totalBytes);
		const end = offset + Buffer.byteLength(page.chunk);
		assert.ok(end <= totalBytes);
		assert.equal(page.next_offset, end < totalBytes ? end : null);
		chunks.push(page.chunk);
		offset = page.next_offset;
	} while (offset !== null);

	const raw = chunks.join("");
	assert.equal(Buffer.byteLength(raw), totalBytes);
	assert.ok(chunks.length > 1, "Expected a paginated report");
	const report = JSON.parse(raw);
	assert.equal(report.status, "ok");
	assert.equal(report.project_source_files, FILE_COUNT);
	assert.equal(report.total_source_files, FILE_COUNT);
	assert.deepEqual(report.map.map(({ file }) => file).sort(), expectedFiles);
	return { files: report.map.length, pages: chunks.length, bytes: totalBytes };
}

async function checkActionInputs(client, tools, project) {
	// REQ-020: validate what discovery advertises and what the server actually accepts.
	// The command has one constrained position and accepts any number of later arguments.
	const validator = new Ajv2020({ strictTuples: false });
	const schemas = new Map(
		tools.map((tool) => [tool.name, validator.compile(tool.inputSchema)]),
	);
	const cases = [
		["anvil_uat", "capture_cli", { command: ["echo", "", " "] }],
		["anvil_uat", "capture_http", { url: "http://127.0.0.1" }],
		[
			"anvil_uat",
			"record_check",
			{ check_id: "one", evidence_path: "uat/evidence/review.txt" },
		],
		["anvil_uat", "record_fix", { check_id: "one", description: "Rebuilt" }],
		["anvil_state", "handoff_save", { content: "Read the log" }],
		[
			"anvil_state",
			"solution_add",
			{ title: "Resolved", body: "Rebuild after changes" },
		],
		["anvil_state", "feedback_add", { title: "Check help" }],
		["anvil_state", "record_receipt", { stage: "plan" }],
		["anvil_state", "result_read", { result_id: "0".repeat(32) }],
	];
	for (const [name, action, fields] of cases) {
		const valid = schemas.get(name);
		assert.ok(valid({ action, ...fields }), action);
		for (const key of Object.keys(fields)) {
			const incomplete = { action, ...fields };
			delete incomplete[key];
			const blank = {
				action,
				...fields,
				[key]: key === "command" ? [" ", "echo"] : "\u0085 \t",
			};
			for (const args of [incomplete, blank]) {
				const label = `${action} invalid ${key}: ${JSON.stringify(args)}`;
				assert.equal(valid(args), false, label);
				const result = await client.callTool(
					{ name, arguments: { cwd: project, ...args } },
					{ timeout: TIMEOUT_MS },
				);
				assert.equal(result.isError, true, label);
				assert.equal(result.structuredContent.status, "error", label);
				assert.ok(result.structuredContent.error.includes(key), label);
			}
		}
	}
	const capture = await callTool(client, "anvil_uat", {
		action: "capture_cli",
		cwd: project,
		command: [
			"/bin/sh",
			"-c",
			'test "$#" -eq 1 && test -z "$1" && printf ready',
			"--",
			"",
		],
	});
	assert.equal(capture.exit_code, 0);
	assert.equal(capture.stdout_preview, "ready");
}

async function checkClient(mode, transport, project, expectedFiles) {
	const client = new Client(
		{ name: "Anvil offline acceptance", version: "1.0.0" },
		mode.options,
	);
	const errors = [];
	client.onerror = (error) => errors.push(error.message);
	let map;
	let version;
	try {
		await client.connect(transport, { timeout: TIMEOUT_MS });
		assert.equal(
			client.getProtocolEra(),
			mode.era,
			`Expected the ${mode.era} protocol era`,
		);
		version = client.getNegotiatedProtocolVersion();
		assert.equal(
			version,
			mode.era === "modern" ? MODERN_VERSION : LEGACY_VERSION,
		);
		const { tools } = await client.listTools(undefined, {
			timeout: TIMEOUT_MS,
		});
		assert.deepEqual(tools.map(({ name }) => name).sort(), TOOL_NAMES);
		map = await readMap(client, project, expectedFiles);
		await checkActionInputs(client, tools, project);
	} finally {
		await client.close();
	}
	assert.deepEqual(errors, [], "Unexpected SDK onerror callbacks");
	return { protocol: version, tools: TOOL_NAMES.length, ...map, errors };
}

async function checkTransports(anvil, project, env, expectedFiles) {
	const server = spawn(
		anvil,
		["mcp-http", "--host", "127.0.0.1", "--port", "0"],
		{
			cwd: project,
			env: { ...env, ANVIL_MCP_TOKEN: TEST_TOKEN },
			stdio: ["ignore", "ignore", "pipe"],
		},
	);
	const closed = new Promise((resolve) => server.once("close", resolve));
	const failures = [];
	try {
		const address = await waitForHttpAddress(server);
		const runMcp = join(dirname(anvil), "..", "scripts", "run-mcp.sh");
		const envAssignments = Object.entries(env).map(
			([key, value]) => `${key}=${value}`,
		);
		const transports = {
			stdio: () =>
				new StdioClientTransport({
					command: "/usr/bin/env",
					args: ["-i", ...envAssignments, "/bin/sh", runMcp],
					cwd: project,
				}),
			http: () =>
				new StreamableHTTPClientTransport(address, {
					requestInit: {
						headers: { Authorization: `Bearer ${TEST_TOKEN}` },
						redirect: "error",
					},
				}),
		};
		for (const [transport, createTransport] of Object.entries(transports)) {
			for (const mode of MODES) {
				const label = `${transport} ${mode.name}`;
				try {
					const result = await checkClient(
						mode,
						createTransport(),
						project,
						expectedFiles,
					);
					console.log(`${label} PASS ${JSON.stringify(result)}`);
				} catch (error) {
					failures.push(`${label} FAIL ${error.message}`);
				}
			}
		}
	} finally {
		await closeHttpServer(server, closed);
	}
	if (failures.length) throw new Error(failures.join("\n"));
}

assert.ok(
	process.env.ANVIL_BIN && isAbsolute(process.env.ANVIL_BIN),
	"Set ANVIL_BIN to an absolute path",
);
const anvil = await realpath(process.env.ANVIL_BIN);
const temp = await mkdtemp(join(tmpdir(), "anvil-mcp-client-"));
try {
	const root = await realpath(temp);
	const project = join(root, "project");
	const env = {
		HOME: join(root, "home"),
		PATH: "/usr/bin:/bin",
		TMPDIR: root,
		ANVIL_DATA_DIR: join(root, "data"),
		GIT_CEILING_DIRECTORIES: root,
		GIT_CONFIG_NOSYSTEM: "1",
	};
	await Promise.all(
		[env.HOME, env.ANVIL_DATA_DIR, project].map((directory) =>
			mkdir(directory),
		),
	);
	const expectedFiles = await makeProject(project);
	await checkTransports(anvil, project, env, expectedFiles);
} finally {
	await rm(temp, { recursive: true, force: true });
}
