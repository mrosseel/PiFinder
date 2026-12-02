# pifinder-diagnostics EVENT [DETAIL] [ATTACHMENT]: write one diagnostics
# record (ADR 0038). Each failure path calls it: the upgrade, the watchdog
# and the space guard. A record is plain text: the event, the generation,
# the free space, the state of pifinder.service, the attachment (for
# example the upgrade error) and the end of the journal.
#
# The record goes to three places, so that it can be read in each state:
# - DIR (/var/lib/pifinder/diagnostics), the newest KEEP records. The
#   recovery screen and the web log download read it.
# - FW/PIFINDER-DIAG.TXT on the FAT partition, the newest record only. Any
#   PC with a card reader can read it, with no network.
# - DATA (PiFinder_data/diagnostics), the newest KEEP records, written as
#   the pifinder user. The Samba share shows it when the app does not run.
#
# A failure path calls this script, so it never stops that path: it always
# exits 0. Each record is at most MAX bytes. The environment variables
# PIFINDER_DIAG_DIR, PIFINDER_DIAG_FIRMWARE and PIFINDER_DIAG_DATA replace
# the three places in the VM test.
{ pkgs }:

pkgs.writeShellApplication {
  name = "pifinder-diagnostics";
  runtimeInputs = with pkgs; [ coreutils findutils gnugrep util-linux systemd ];
  # No errexit: a step that fails must not stop the next ones.
  bashOptions = [ "nounset" "pipefail" ];
  text = ''
    EVENT=''${1:-unknown}
    DETAIL=''${2:-}
    ATTACH=''${3:-}
    DIR=''${PIFINDER_DIAG_DIR:-/var/lib/pifinder/diagnostics}
    FW=''${PIFINDER_DIAG_FIRMWARE:-/boot/firmware}
    DATA=''${PIFINDER_DIAG_DATA:-/home/pifinder/PiFinder_data/diagnostics}
    KEEP=5
    MAX=1048576
    NAME="$(date -u +%Y%m%d-%H%M%S)-$EVENT.txt"

    record() {
      CURRENT=$(readlink -f /run/current-system)
      STATE="not confirmed"
      grep -qxF "$CURRENT" /var/lib/pifinder/confirmed-generations 2>/dev/null \
        && STATE="confirmed"
      RECOVERY=no
      [ -e /run/pifinder-recovery-mode ] && RECOVERY=yes
      echo "PiFinder diagnostics record"
      echo "Event:         $EVENT"
      echo "Detail:        $DETAIL"
      echo "Time (UTC):    $(date -u '+%Y-%m-%d %H:%M:%S')"
      echo "Running:       $CURRENT ($STATE)"
      echo "Boot default:  $(readlink -f /nix/var/nix/profiles/system)"
      echo "Recovery mode: $RECOVERY"
      echo "Build:         $(cat /var/lib/pifinder/current-build.json 2>/dev/null)"
      echo
      echo "== Free space =="
      df -h / /nix/store /home/pifinder/PiFinder_data "$FW" 2>&1
      echo
      echo "== pifinder.service =="
      systemctl status pifinder.service --no-pager --lines 0 2>&1
      if [ -n "$ATTACH" ] && [ -r "$ATTACH" ]; then
        echo
        echo "== $ATTACH =="
        cat "$ATTACH"
      fi
      echo
      echo "== Journal: pifinder.service, last 200 lines =="
      journalctl -b -u pifinder.service --no-pager -n 200 2>&1
      echo
      echo "== Journal: pifinder-upgrade.service, last 100 lines =="
      journalctl -b -u pifinder-upgrade.service --no-pager -n 100 2>&1
      echo
      echo "== Journal: this boot, last 300 lines =="
      journalctl -b --no-pager -n 300 2>&1
    }

    # Delete all but the KEEP newest records in the folder $1, as user $2.
    prune() {
      local old
      find "$1" -maxdepth 1 -type f -regextype posix-extended \
        -regex '.*/[0-9]{8}-[0-9]{6}-[a-z-]+\.txt' -printf '%f\n' 2>/dev/null \
        | sort -r | tail -n +$((KEEP + 1)) | while read -r old; do
          runuser -u "$2" -- rm -f -- "$1/$old"
        done
    }

    if ! mkdir -p "$DIR"; then
      echo "pifinder-diagnostics: cannot make $DIR" >&2
      exit 0
    fi
    TMP="$DIR/.$NAME.tmp"
    # head stops a long record at MAX bytes; the pipe then fails on purpose,
    # so the check is on the file, not on the exit code of the pipe.
    record 2> /dev/null | head -c "$MAX" > "$TMP"
    if [ ! -s "$TMP" ] || ! mv -f "$TMP" "$DIR/$NAME"; then
      rm -f "$TMP"
      echo "pifinder-diagnostics: cannot write $DIR/$NAME" >&2
      exit 0
    fi
    prune "$DIR" root
    echo "pifinder-diagnostics: wrote $DIR/$NAME"

    # The FAT partition: a new file, then a rename, as pifinder-bootcount.
    if mountpoint -q "$FW"; then
      if cp "$DIR/$NAME" "$FW/PIFINDER-DIAG.TXT.tmp" \
        && sync -f "$FW/PIFINDER-DIAG.TXT.tmp" \
        && mv -f "$FW/PIFINDER-DIAG.TXT.tmp" "$FW/PIFINDER-DIAG.TXT"; then
        sync -f "$FW/PIFINDER-DIAG.TXT"
      else
        rm -f "$FW/PIFINDER-DIAG.TXT.tmp"
        echo "pifinder-diagnostics: cannot copy to $FW" >&2
      fi
    fi

    # The data folder belongs to the pifinder user: write as that user, so
    # that root never opens a path in it and a symlink cannot redirect the
    # write.
    if id pifinder > /dev/null 2>&1; then
      if runuser -u pifinder -- mkdir -p "$DATA" \
        && runuser -u pifinder -- tee "$DATA/$NAME" < "$DIR/$NAME" > /dev/null; then
        prune "$DATA" pifinder
      else
        echo "pifinder-diagnostics: cannot copy to $DATA" >&2
      fi
    fi
    exit 0
  '';
}
