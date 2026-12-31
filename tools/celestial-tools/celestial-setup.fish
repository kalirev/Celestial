#!/usr/bin/env fish
# Celestial one-time setup. Safe to re-run: it skips what is already in place.
#   1. GSC star catalog for the CCD Simulator   (only with --with-gsc; COPR valnyz/gsc, needs sudo once)
#   2. StellarSolver index files 4204-4210      (no sudo; ~/.local/share/kstars/astrometry; resumable)
#   3. Siril check                              (your Flatpak is used as-is)
#   4. rig_doctor report                         (what is still missing, if anything)
# Index 4204-4210 cover the native 500 mm field (~38'x21') and the CCD Simulator (~46'x37').
# The 3x Barlow field (13'x7') would need 4201-4203 (large); planets are centred without solving, so they are skipped.

set -l here (dirname (status filename))
set -l idx ~/.local/share/kstars/astrometry
set -l base http://data.astrometry.net/4200

echo "== 1/4 GSC (simulator star catalog)"
if not contains -- --with-gsc $argv
    echo "   skipped (real-hardware setup; add --with-gsc to install it for simulator tests)"
else if command -q gsc
    echo "   gsc already installed: "(command -v gsc)
else
    sudo dnf copr enable -y valnyz/gsc; and sudo dnf install -y gsc
    or echo "   !! GSC install failed (the COPR may have no Fedora "(rpm -E %fedora)" build). Tell Claude; build-from-source is the fallback."
end

echo "== 2/4 StellarSolver index files -> $idx"
mkdir -p $idx
for n in 4204 4205 4206 4207 4208 4209 4210
    if test -n "$(path filter $idx/index-$n.fits $idx/index-$n-00.fits)"
        echo "   $n: present"
        continue
    end
    # single file for the wide series, 12 or 48 pieces for the narrow ones; stop at the first piece that doesn't exist
    if curl -fsIL $base/index-$n.fits >/dev/null 2>&1
        echo "   $n: downloading 1 file"
        curl -fL --retry 3 -C - -o $idx/index-$n.fits.part $base/index-$n.fits; and mv $idx/index-$n.fits.part $idx/index-$n.fits
    else
        set -l got 0
        for i in (seq -w 0 47)
            set -l f index-$n-$i.fits
            test -f $idx/$f; and set got (math $got + 1); and continue
            curl -fsIL $base/$f >/dev/null 2>&1; or break
            printf "   %s: piece %s\r" $n $i
            curl -fsL --retry 3 -C - -o $idx/$f.part $base/$f; and mv $idx/$f.part $idx/$f; and set got (math $got + 1)
        end
        echo "   $n: $got pieces"
    end
end
du -sh $idx

echo "== 3/4 Siril"
if command -q siril-cli
    echo "   siril-cli: "(command -v siril-cli)
else if flatpak info org.siril.Siril >/dev/null 2>&1
    echo "   Flatpak "(flatpak info org.siril.Siril | string match -r 'Version: .*' | string trim)" (used via flatpak run --command=siril-cli)"
else
    echo "   !! Siril not found: flatpak install flathub org.siril.Siril"
end

echo "== 4/4 rig_doctor (Ekos must be running for the device and field checks)"
python3 $here/celestial_control.py --tool rig_doctor

echo
echo "If GSC was just installed: fully quit KStars, log out and back in (GSCDAT is set at login), then start Ekos."
