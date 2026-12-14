---
title: "Sub-10ms PreInvocation fast-path and Python 3.9 compatibility"
date: 2026-12-13
tags: [latency, hooks, python39, minimal-path]
---

# Sub-10ms PreInvocation fast-path and Python 3.9 compatibility

Handle PreInvocation invocationNum > 0 directly in POSIX sh (<6ms) before spawning Python, avoid Python 3.12+ f-string backslashes for /usr/bin/python3 3.9.6 fallback, and use git symbolic-ref --short HEAD to detect unborn protected branches.
