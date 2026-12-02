# pifinder-space-guard [LOW_BYTES]: when the free space of /nix/store is
# below LOW_BYTES, delete the store paths that no generation uses and the
# delta work files. The pifinder-space-guard unit runs it before the app
# starts (nixos/services.nix). All generations are garbage collector roots,
# so no generation is lost. When it deletes paths, it writes a diagnostics
# record (nixos/pkgs/diagnostics.nix).
{ pkgs, lowSpaceBytes, diagnostics }:

pkgs.writeShellApplication {
  name = "pifinder-space-guard";
  runtimeInputs = (with pkgs; [ nix coreutils ]) ++ [ diagnostics ];
  text = ''
    LOW=''${1:-${toString lowSpaceBytes}}
    free_bytes() { df --output=avail -B1 /nix/store | tail -n 1 | tr -d ' '; }
    FREE=$(free_bytes)
    if [ "$FREE" -ge "$LOW" ]; then
      exit 0
    fi
    echo "SD card full: $FREE bytes free. Deleting unused store paths."
    rm -rf /var/lib/pifinder/delta-work
    nix-store --gc || echo "nix-store --gc failed"
    AFTER=$(free_bytes)
    echo "$AFTER bytes free now."
    pifinder-diagnostics space-freed "SD card full: $FREE bytes free before, $AFTER after"
  '';
}
