#!/bin/sh
cd "$(dirname "$0")/.." || exit 1
JSC=/System/Library/Frameworks/JavaScriptCore.framework/Versions/Current/Helpers/jsc
python3 tests/midday.py & python3 tests/holdout.py & wait
if [ -x "$JSC" ]; then "$JSC" tests/test_engine.js; else node tests/test_engine.js; fi
if [ -x "$JSC" ]; then "$JSC" -m tests/test_clock.mjs; else node tests/test_clock.mjs; fi
