#!/usr/bin/env fish
# Read-only: list the D-Bus methods/properties KStars + Ekos expose on THIS install.
# Nothing is called; it only introspects. Run with KStars open and Ekos started.
#   fish ~/llm-tune/scripts/dump-ekos-dbus.fish
set out ~/llm-tune/ekos-dbus.txt
echo "# KStars D-Bus introspection "(date -Iseconds) > $out

# discover every object path KStars registers, then introspect each one
set paths (gdbus introspect --session --dest org.kde.kstars --object-path / --recurse 2>/dev/null | string match -r '^\s*node (/\S+)' | string replace -r '^\s*node ' '')
if test (count $paths) -eq 0
    set paths /KStars /KStars/Ekos /KStars/Ekos/Capture /KStars/Ekos/Align /KStars/Ekos/Focus /KStars/Ekos/Mount /KStars/Ekos/Guide /KStars/Ekos/Scheduler /KStars/INDI
end
for p in $paths
    echo "" >> $out
    echo "===== $p" >> $out
    gdbus introspect --session --dest org.kde.kstars --object-path $p 2>&1 \
        | string match -v -r 'org\.freedesktop\.DBus\.(Peer|Introspectable|Properties)' >> $out
end
echo "wrote "(count $paths)" objects to $out"
grep -c "^\s*[a-zA-Z]*(" $out | read n; and echo "about $n methods"
