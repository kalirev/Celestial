#!/usr/bin/env fish
# Run from the repo root before every push. Prints matches; "CLEAN" means nothing private was found.
# Checks tracked and staged files only.
set -l me (whoami)
set -l host (hostname)
set -l pats \
    '33\.97[0-9]*' '-?117\.3[3-6][0-9]*' '33°58' '117°20' '1021 ft' \
    "/home/$me" "\b$me\b" "\b$host\b" \
    'ghp_[A-Za-z0-9]{20,}' 'hf_[A-Za-z0-9]{20,}' 'sk-[A-Za-z0-9]{20,}' 'Bearer [A-Za-z0-9._-]{20,}' \
    '[0-9]{8}_[0-9]{6}\.(jpe?g|png)'
set -l hits 0
for p in $pats
    set -l out (git grep -nIE -e "$p" -- . ':!scripts/redact-check.fish' 2>/dev/null)
    if test (count $out) -gt 0
        echo "== $p"; printf '   %s\n' $out
        set hits (math $hits + (count $out))
    end
end
test $hits -eq 0; and echo CLEAN; or echo "$hits match(es): review before pushing"
