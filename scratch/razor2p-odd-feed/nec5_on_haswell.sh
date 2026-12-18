#!/bin/bash
# NEC5_EXE stand-in for antennaknobs' NEC5Engine on Rocketlake: ships the
# engine's model.nec (in the cwd it was given) to Haswell, runs licensed
# NEC-5 there as a black box under a shared timing lock, and copies the
# printout back as model.out. Licensed NEC-5 only ever runs on Haswell.
set -euo pipefail
cat > /dev/null   # the engine's stdin answers (file names) are not needed
remote=$(ssh -o BatchMode=yes haswell 'mktemp -d /tmp/ak12-nec5.XXXXXX')
scp -q model.nec "haswell:$remote/m.nec"
ssh -o BatchMode=yes haswell "cd $remote && OMP_NUM_THREADS=1 flock -s ~/timing.lock \
  ~/stevenmburns/bench-nec42/exe/nec5-ripplefix m.nec m.out > run.log 2>&1; echo \$? > rc"
scp -q "haswell:$remote/m.out" model.out || true
rc=$(ssh -o BatchMode=yes haswell "cat $remote/rc; rm -rf $remote")
exit "$rc"
