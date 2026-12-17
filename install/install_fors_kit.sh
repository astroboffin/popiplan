#!/bin/bash
# Build the ESO FORS pipeline kit (CPL, EsoRex, recipes, static calibrations) into a
# directory of your own. No root needed.
#
#   install/install_fors_kit.sh [PREFIX]        default PREFIX: <project>/sw/fors
#
# Needs a C/C++/Fortran toolchain: on Ubuntu/Debian
#   sudo apt install g++ gfortran zlib1g-dev libcurl4-openssl-dev make pkg-config
# on macOS the Xcode command line tools plus gfortran (e.g. "brew install gcc").
set -euo pipefail

KIT=fors-kit-5.8.7-6
URL=https://ftp.eso.org/pub/dfs/pipelines/instruments/fors/$KIT.tar.gz

here=$(cd "$(dirname "$0")/.." && pwd)
prefix=${1:-$here/sw/fors}
src=$here/sw/src
jobs=$( (nproc || sysctl -n hw.ncpu) 2>/dev/null | head -1)

mkdir -p "$src" "$prefix"
cd "$src"
if [ ! -s $KIT.tar.gz ]; then
    curl -fL -o $KIT.tar.gz "$URL"
fi
# the checksum file holds the output of POSIX cksum
curl -fsSL -o $KIT.tar.gz.cksum "$URL.cksum"
if [ "$(cksum < $KIT.tar.gz | cut -d' ' -f1,2)" != "$(cut -d' ' -f1,2 $KIT.tar.gz.cksum)" ]; then
    echo "checksum of $KIT.tar.gz does not match $URL.cksum" >&2
    exit 1
fi
rm -rf $KIT
tar xzf $KIT.tar.gz
cd $KIT

# Both directories exist, so the script asks no questions. -ignore_esorex_rc keeps it
# from writing ~/.esorex/esorex.rc: the tools pass --recipe-dir themselves.
./install_pipeline -ignore_esorex_rc "-makeopts=-j$jobs" "$prefix" "$prefix" < /dev/null

echo
echo "installed in $prefix"
LD_LIBRARY_PATH=$prefix/lib:${LD_LIBRARY_PATH:-} "$prefix/bin/esorex" \
    --recipe-dir="$(ls -d "$prefix"/lib*/esopipes-plugins | head -1)" --recipes
