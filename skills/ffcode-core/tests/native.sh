#!/usr/bin/env bash
# C/C++ and Arduino support of the ffcode CLI on throwaway repos (no compiler needed). Usage: tests/native.sh (run by run.sh)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
FF="python3 $HERE/../scripts/ffcode.py"
N="$(mktemp -d)"; trap 'rm -rf "$N"' EXIT
fail() { echo "FAIL: $1"; exit 1; }
has() { grep -q -- "$2" <<<"$1" || fail "$3"; }
hasnt() { if grep -q -- "$2" <<<"$1"; then fail "$3"; fi; }
newrepo() { mkdir -p "$1"; cd "$1"; git init -q -b main; git config user.email t@t; git config user.name t; }

# --- Arduino sketch with a nested TypeScript client: detection, map, lint, architecture
newrepo "$N/sketch"
mkdir -p fw/boat web/src
cat > fw/boat/boat.ino <<'CPP'
#include <Wire.h>
#include "gnss.h"
#include "display.h"
void setup() {
  gnssBegin(4);
}
void loop() {}
CPP
cat > fw/boat/gnss.h <<'CPP'
#pragma once
#define GNSS_BAUD 460800
struct GnssFix { double lat; };
void gnssBegin(int pin);
CPP
cat > fw/boat/gnss.cpp <<'CPP'
#include "gnss.h"
#include "display.h"
#include <string.h>

class Parser {
 public:
  Parser() : count_{0}, ready_(false) {
    count_ = 1;
  }

 private:
  int count_;
  bool ready_;
};

static uint32_t IRAM_ATTR boatIdHash(const char *id,
                                     std::map<int, int> seeds) {
  for (int i = 0; i < 3; i++) {
    if (id[i]) { seeds[i] = 1'000; }
  }
  return 0;
}

void gnssBegin(int pin) {
  char buf[8];
  strcpy(buf, "x");  // TODO
  snprintf(buf, sizeof buf, "strcpy(%d)", pin);
  // displayDraw(pin);
  // boot(NULL), then the loop yields in delay()
  // still yields in the delay()
  try { boatIdHash(buf, {}); } catch (...) {}
}

void tooMany(int a, int b, int c, int d, int e, int f) {
  auto cb = [](int x) { return x; };
  server.on("/", []() { handle(); });
}
CPP
cat > fw/boat/display.h <<'CPP'
#ifndef DISPLAY_H
#define DISPLAY_H
void displayDraw(int v);
#endif
CPP
cat > fw/boat/display.cpp <<'CPP'
#include "display.h"
void displayDraw(int v) {}
CPP
cat > fw/boat/legacy.h <<'CPP'
using namespace std;
inline void legacy() {}
CPP
printf 'default_fqbn: esp32:esp32:esp32\n' > fw/boat/sketch.yaml
echo '{"scripts":{"build":"tsc"}}' > web/package.json; echo '{}' > web/tsconfig.json
printf 'export const a=1\n' > web/src/a.ts; printf 'import {a} from "./a"\n' > web/src/b.ts
git add -A; git commit -qm init

out=$($FF init --dry-run); has "$out" "'cpp'" init-cpp; has "$out" "'arduino'" init-arduino; has "$out" "'typescript'" init-nested-ts
has "$out" "arduino-cli compile --warnings all fw/boat" init-arduino-build; has "$out" "npm --prefix web run build" init-nested-build
$FF init >/dev/null; out=$($FF config --validate); has "$out" "0 error" validate; hasnt "$out" "language 'cpp'" validate-lang

$FF map >/dev/null
out=$($FF find boatIdHash); has "$out" "fw/boat/gnss.cpp:16: function boatIdHash" find-function
has "$($FF find Parser)" "class Parser" find-class; has "$($FF find GnssFix)" "struct GnssFix" find-struct
has "$($FF find GNSS_BAUD)" "define GNSS_BAUD" find-define
hasnt "$($FF find DISPLAY_H)" "define" find-skips-guard

out=$($FF lint --rules GUARD,USINGNS,UNSAFE,PARAM,CATCH,CODE,TODO || true)
has "$out" "fw/boat/legacy.h:1: " guard-missing; hasnt "$out" "display.h" guard-ifndef; has "$out" "^USINGNS" usingns
has "$out" "^UNSAFE (1)" unsafe-once; has "$out" "tooMany: 6 parameters" params; hasnt "$out" "boatIdHash: " params-template
has "$out" "^CATCH" catch; has "$out" "^CODE (1)" commented-code; has "$out" "^TODO" todo
python3 - <<'PY'
import re, pathlib
p = pathlib.Path(".ffcode/config.toml"); p.write_text(p.read_text().replace("max_function_lines = 50", "max_function_lines = 5"))
PY
out=$($FF lint --rules FUNC || true); has "$out" "boatIdHash: 7 lines" func-length; has "$out" "gnssBegin: 9 lines" func-length-2
hasnt "$out" " for: \| if: \| catch: " func-keywords; hasnt "$out" "Parser: " func-ctor-short

out=$($FF arch infer --packages)
has "$out" 'paths = \["fw/boat/gnss.cpp", "fw/boat/gnss.h"\]' arch-pair
grep -A5 'name = "gnss"' <<<"$out" | grep -q 'may_import = \["display"\]' || fail arch-include-edge
has "$out" 'name = "a"' arch-keeps-ts
$FF arch infer --packages --write >/dev/null
printf '#include "gnss.h"\n' >> fw/boat/display.cpp
has "$($FF lint --rules ARCHDEP || true)" "layer 'display' imports 'gnss'" arch-dep
has "$($FF arch infer --packages --check)" "CYCLE    display, gnss" arch-cycle
printf 'fw/boat/gnss.cpp:27:3: error: boom\n' | $FF debug log - | grep -q "frames in this repo" || fail debug
printf 'fw/boat/gnss.cpp:27:3: error: boom\n' | $FF debug log - | grep -q "1 frames" || fail debug-frame

# --- many flat modules, split include/ + src/ layout, PlatformIO, CMake, tests map
newrepo "$N/lib"
mkdir -p include/nav src test
for i in $(seq 1 14); do printf '#pragma once\n' > include/nav/m$i.h; printf '#include <nav/m%s.h>\nint m%s() { return 0; }\n' $i $i > src/m$i.cpp; done
printf '#include "nav/m1.h"\n#include <vector>\n' >> src/m2.cpp
printf '#include "nav/m1.h"\nint main() { return 0; }\n' > test/test_m1.cpp
printf '[env:native]\nplatform = native\n' > platformio.ini; printf 'BasedOnStyle: LLVM\n' > .clang-format
git add -A; git commit -qm init
out=$($FF init --dry-run); has "$out" "pio run" init-pio; has "$out" "pio test" init-pio-test; has "$out" "clang-format --dry-run --Werror" init-format
$FF init >/dev/null; out=$($FF arch infer --packages)
has "$out" 'paths = \["include/nav/m1.h", "src/m1.cpp"\]' arch-split-layout
grep -A5 'name = "m2"' <<<"$out" | grep -q 'may_import = \["m1"\]' || fail arch-angle-include
$FF map >/dev/null; has "$($FF tests-for include/nav/m1.h)" "test/test_m1.cpp" tests-for

newrepo "$N/cm"
printf 'project(x)\nenable_testing()\n' > CMakeLists.txt; printf 'int main() { return 0; }\n' > main.cc
git add -A; git commit -qm init
out=$($FF init --dry-run); has "$out" "cmake --build build" init-cmake; has "$out" "ctest --test-dir build" init-ctest
echo "native ok"
