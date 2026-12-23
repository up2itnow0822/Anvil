export default [
	{
		files: ["**/*.{js,mjs,cjs}"],
		languageOptions: {
			globals: {
				AbortSignal: "readonly",
				Buffer: "readonly",
				console: "readonly",
				process: "readonly",
				URL: "readonly",
			},
		},
		rules: {
			"no-constant-binary-expression": "error",
			"no-debugger": "error",
			"no-dupe-keys": "error",
			"no-duplicate-case": "error",
			"no-fallthrough": "error",
			"no-loss-of-precision": "error",
			"no-undef": "error",
			"no-unreachable": "error",
			"no-unsafe-finally": "error",
			"no-unused-vars": "error",
		},
	},
];
