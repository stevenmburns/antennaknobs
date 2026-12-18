#!/bin/sh
# NEC5_EXE stand-in for CI (AK#1329): momwire's NEC-5 drop-in behind the
# prompt protocol NEC5Engine drives. The licensed NEC-5 reads two file names
# from stdin (input, then output); momwire's launchers take them as argv and
# never read stdin. This shim is the whole difference.
#
# The launcher is the one installed beside this interpreter's momwire, bs2 by
# default; MOMWIRE_NEC5_LAUNCHER names another (a basis rides on the launcher's
# own name, e.g. momwire-nec5-razor2p). Exit codes are not trusted by the
# engine (it reads the printout), and the launcher always exits 0.
read -r inp
read -r out
launcher=${MOMWIRE_NEC5_LAUNCHER:-$(command -v momwire-nec5-bs2)}
[ -n "$launcher" ] || { echo "momwire-nec5-bs2 is not on PATH" >&2; exit 1; }
exec "$launcher" "$inp" "$out"
