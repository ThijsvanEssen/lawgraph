#!/bin/sh
# Every week: link everything again, then fetch what the graph refers to and lacks.
# The full semantic steps come first: a text loaded long ago can name a law loaded this week, and what it names
# and is missing is what `expand-graph` then fetches.
#
# Step by step, each under the lock on its own (scripts/step.sh), so the polls run in between: the run as a whole
# takes hours, one step minutes. The steps are those of `semantic all`, in its order (`semantic all --list`), but:
# - the steps with no --since that are named below are left to the daily run: it ran them with the same arguments
#   this same day, and runs them again at 00:00 UTC. What the steps of this run change reaches them then;
# - rechtspraak-citations is left to the daily run: a judgment cited by ECLI that is not loaded yet is a stub the
#   edge already reaches, and fills when it comes; the run over all (1h58m) adds nothing new each week;
# - rechtspraak-series comes at the very end;
# - rechtspraak (the article citations: a law loaded this week takes its citations over), bwb-definitions and
#   bwb-amounts go in slices of RECHTSPRAAK_SLICE judgments (default 100000), DEFINITIONS_SLICE and AMOUNTS_SLICE
#   regulations (default 5000).
# A failing step does not stop the run; at the end the failures, and the steps skipped because a poll held the lock
# past LAWGRAPH_LOCK_WAIT, are told through one alert. Each step adds what did not end well, with its reason, to the
# record of the run (LAWGRAPH_RUN_RECORD, see _run.sh); a skip and a slice that goes no further are added here.
# The nightly run comes at 00:00 UTC and waits an hour for the lock: from LAWGRAPH_WEEKLY_UNTIL (HHMM UTC, default 2330,
# on the day this run began) no step starts. What is left waits for next week and is told through that one alert.
cd "$(dirname "$0")/.." || exit 1
. scripts/_alert.sh
LOG_DIR="${LAWGRAPH_LOG_DIR:-$HOME/Library/Logs/lawgraph}"
mkdir -p "$LOG_DIR"
LAWGRAPH_RUN_RECORD="${TMPDIR:-/tmp}/lawgraph-record-weekly-$$"
export LAWGRAPH_RUN_RECORD
: > "$LAWGRAPH_RUN_RECORD"
trap 'rm -f "$LAWGRAPH_RUN_RECORD"' EXIT
failures=""
skipped=""
left=""
began_on=$(date -u +%F)
# what a step that ended so is remembered by: a failure, or a skip (75: it waited its hour for the lock)
ended() {  # ended <rc> <what>
  case $1 in
    0) ;;
    75)
      skipped="${skipped:+$skipped; }$2"
      printf 'skipped\t%s\t\n' "$2" >> "$LAWGRAPH_RUN_RECORD"
      ;;
    *) failures="${failures:+$failures; }$2" ;;
  esac
}
stuck() {  # stuck <semantic step> <why>: a run in slices that goes no further
  failures="${failures:+$failures; }lawgraph semantic $1: $2"
  printf 'stuck\tlawgraph semantic %s\t%s\n' "$1" "$2" >> "$LAWGRAPH_RUN_RECORD"
}
too_late() {  # whether the time for a new step is over
  [ "$(date -u +%F)" != "$began_on" ] || [ "$(date -u +%H%M)" -ge "${LAWGRAPH_WEEKLY_UNTIL:-2330}" ]
}
left_for_next_week() {  # left_for_next_week <the step>
  left="${left:+$left; }$1"
  printf 'late\t%s\t\n' "$1" >> "$LAWGRAPH_RUN_RECORD"
}
run() {  # run <lawgraph args...>: one step under the lock
  if too_late; then
    left_for_next_week "lawgraph $*"
    return 0
  fi
  sh scripts/step.sh "$@"
  rc=$?
  ended $rc "lawgraph $*"
  return $rc
}
slices() {  # slices <semantic step> <size>: its run over all, slice by slice, until one reads nothing
  after=""
  n=0
  while :; do
    n=$((n + 1))
    if [ "$n" -gt "${MAX_SLICES:-200}" ]; then  # a run over all is far fewer slices
      stuck "$1" "more than ${MAX_SLICES:-200} slices"
      return 1
    fi
    if too_late; then
      left_for_next_week "lawgraph semantic $1${after:+ --after $after}"
      return 0
    fi
    # the output is read for where to go on: in this shell, not in the subshell of $(…)
    out=$(sh scripts/step.sh semantic "$1" ${after:+--after "$after"} --limit "$2" 2>&1)
    rc=$?
    printf '%s\n' "$out"
    if [ $rc -ne 0 ]; then
      ended $rc "lawgraph semantic $1 (after ${after:-the start})"
      return $rc
    fi
    next=$(printf '%s\n' "$out" | sed -n 's/.*go on with --after \([^)]*\)).*/\1/p' | tail -1)
    { [ -n "$next" ] && [ "$next" != None ]; } || return 0
    if [ "$next" = "$after" ]; then  # no step forward: the same slice again and again
      stuck "$1" "no progress after $after"
      return 1
    fi
    after=$next
  done
}

# The members, factions, their seats and vacant seats, which the daily run skips
# (`--skip-members`): a new seat or vacancy shows within a week. A short step.
run retrieve tk-dossiers --since 1d --skip-decisions --skip-documents
run normalize tk-dossiers --since 1d
# The pages of the sitting members of the Eerste Kamer again, and their periods in its
# factions (a change the daily run fetches names the members it is about; a page can change
# without one). Minutes.
run retrieve eerstekamer-persons --sitting
run normalize eerstekamer-persons
# Every toestand of every regulation from the SRU listing (minutes): the daily run asks only for what the SRU
# changed since (`--since`), so a toestand listed without a new date comes within a week.
run retrieve bwb-history
# The CBS tables of areas and the court map per municipality from them: they change once a
# year, so the daily run leaves both out (`weekly`). Seconds.
run retrieve cbs
run normalize cbs
for name in $(.venv/bin/lawgraph semantic all --list); do
  case "$name" in
    rechtspraak-citations | rechtspraak-series) ;;
    bwb-annexes | bwb-publications | bwb-relation-types | \
    eerstekamer | echr | eurlex-cjeu | graph-heat | graph-steps | kst-sru | \
    rechtspraak-conclusions | rechtspraak-duplicates | staatsblad | staatsblad-law-references | \
    tk-amendment-articles | tk-dictum | tk-dossier-outcomes | tk-dossier-relations | tk-government | \
    tk-mvt | tk-mvt-articles | tk-paper-outcomes | tk-transposition-tables | tooi-ministries | verdragenbank) ;;
    rechtspraak) slices rechtspraak "${RECHTSPRAAK_SLICE:-100000}" ;;
    bwb-definitions) slices bwb-definitions "${DEFINITIONS_SLICE:-5000}" ;;
    bwb-amounts) slices bwb-amounts "${AMOUNTS_SLICE:-5000}" ;;
    *) run semantic "$name" ;;
  esac
done
# One round, without its full semantic pass and without the steps that have no --since: the steps above ran in full
# just now and the nightly run does those again within a day. A link from an older text to what the round fetches,
# and what that round newly names, come with next week's run.
run expand-graph --light
run check
# Last, as it takes about two hours and the daily run groups the days of the new judgments: when the time is over,
# this waits for next week and not what only this run does.
run semantic rechtspraak-series

[ ! -s "$LAWGRAPH_RUN_RECORD" ] || tell weekly < "$LAWGRAPH_RUN_RECORD"
if [ -n "$failures" ]; then
  echo "$(date '+%F %T') weekly.sh: FAILED: $failures${skipped:+; skipped: $skipped}${left:+; left for next week: $left}" >> "$LOG_DIR/runs.log"
  exit 1
fi
echo "$(date '+%F %T') weekly.sh: ok${skipped:+, skipped: $skipped}${left:+, left for next week: $left}" >> "$LOG_DIR/runs.log"
