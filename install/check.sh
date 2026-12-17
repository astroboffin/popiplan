#!/bin/bash
# Report what is missing to build the FORS pipeline and to run the tools.
#
#   install/check.sh
#
# Run it before the installation, and again after it: once the Python part is
# installed it also checks the pipeline and the versions of the Python libraries.
# Works on Linux and macOS.

here=$(cd "$(dirname "$0")/.." && pwd)
cd "$here" || exit 1
missing=0

ok()      { printf '  ok      %s\n' "$1"; }
absent()  { printf '  MISSING %s\n' "$1"; missing=$((missing + 1)); }
have()    { command -v "$1" > /dev/null 2>&1; }

system=$(uname -s)
if [ "$system" = Darwin ]; then
    echo "System: macOS $(sw_vers -productVersion 2> /dev/null) $(uname -m)"
else
    echo "System: $system $(uname -m)"
fi

echo "To build the pipeline"
for tool in curl tar gzip cksum make perl pkg-config; do
    if have "$tool"; then ok "$tool"; else absent "$tool"; fi
done
compiler=""
for c in cc gcc clang; do
    if have "$c"; then compiler=$c; break; fi
done
if [ -n "$compiler" ]; then ok "C compiler ($compiler)"; else absent "C compiler"; fi
if have c++ || have g++ || have clang++; then ok "C++ compiler"; else absent "C++ compiler"; fi
if have gfortran; then ok "Fortran compiler (gfortran)"; else absent "Fortran compiler (gfortran)"; fi
if [ -n "$compiler" ]; then
    for header in zlib.h curl/curl.h; do
        if echo "#include <$header>" | "$compiler" -E -x c - > /dev/null 2>&1; then
            ok "header $header"
        else
            absent "header $header"
        fi
    done
fi

echo "For the Python part"
if have uv; then
    ok "uv (installs the Python libraries, and Python itself if needed)"
elif have python3 && python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))'; then
    ok "python3 $(python3 -c 'import platform; print(platform.python_version())')"
else
    absent "uv, or python3 version 3.12 or later"
fi

# free space where the data will go, in GB
free=$(df -Pk "$here" | awk 'NR == 2 { print int($4 / 1048576) }')
echo "Disk: $free GB free in $here"
echo "  the ten test nebulae need about 20 GB, all nebulae about 200 GB"

if [ "$missing" -gt 0 ]; then
    echo
    if [ "$system" = Darwin ]; then
        echo "On macOS: xcode-select --install (compilers, make, headers); brew install gcc pkg-config (gfortran)"
    else
        echo "On Ubuntu or Debian: sudo apt install g++ gfortran make pkg-config perl curl zlib1g-dev libcurl4-openssl-dev"
    fi
fi

echo
if [ -x .venv/bin/fors-atlas ]; then
    .venv/bin/fors-atlas check || missing=$((missing + 1))
else
    echo "The Python part is not installed yet. After installing it, run this script again:"
    echo "it then also checks the pipeline and the versions of the Python libraries."
fi

echo
if [ "$missing" -gt 0 ]; then
    echo "Something is missing, see above."
    exit 1
fi
echo "Nothing is missing."
