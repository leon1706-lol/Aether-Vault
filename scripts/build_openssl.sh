#!/bin/sh
# Static OpenSSL for the Linux wheels (cibuildwheel before-all): the manylinux image has no usable one, and a
# shared libssl would tie the launcher to the soname of the build machine. security.yml fails when a newer
# 3.5 release exists.
# Usage: build_openssl.sh PREFIX
set -eu
VERSION=3.5.10
SHA256=809c73022dfbda5dc7c6c6908cb838d59cbbace61c02f4e6b5cbf0b3c456ca03
PREFIX="$1"
work=$(mktemp -d)
cd "$work"
curl -fsSL -o openssl.tar.gz "https://github.com/openssl/openssl/releases/download/openssl-$VERSION/openssl-$VERSION.tar.gz"
echo "$SHA256  openssl.tar.gz" | sha256sum -c -
tar -xzf openssl.tar.gz
cd "openssl-$VERSION"
# The image's Perl lacks modules Configure needs.
command -v dnf >/dev/null && dnf install -y -q perl-IPC-Cmd perl-Time-Piece >/dev/null
./Configure no-shared no-tests no-docs --prefix="$PREFIX" --libdir=lib --openssldir=/etc/ssl >/dev/null
make -s -j"$(nproc)" >/dev/null
make -s install_sw >/dev/null
rm -rf "$work"
