#!/bin/sh
# Read only, no lock: what fills /var/log/syslog, as counts and megabytes; backlog B243. One pass over this week's and
# last week's file: per day, per program, and per kind of line of a program. Only counts leave the server: of a request
# its first path part alone (/api/nodes, /render/leden), of another line its first word, never an address, a user,
# a whole path or a term. Writes nothing.
FILES=${SYSLOG_FILES:-/var/log/syslog.1 /var/log/syslog}
echo "== $(date -u '+%F %T') UTC"
# shellcheck disable=SC2086
ls -l $FILES | awk '{ printf "%.0f MB %s\n", $5 / 1048576, $NF }'
# shellcheck disable=SC2086
LC_ALL=C nice -n 19 awk '
  function word(w) { return w ~ /^[][A-Za-z_.]+:?$/ ? w : "#" }
  function kind(first,   msg, path, part) {
    if (program == "lawgraph-api") {
      if ($(first + 2) !~ /^\[[A-Z]+\]$/) return "(line without a level)"
      if ($(first + 3) != "api.middleware:") return $(first + 2) " " word($(first + 3))
      for (path = first + 4; path <= first + 9 && path <= NF; path++) if ($path ~ /^\//) break
      if ($path !~ /^\//) return $(first + 2) " api.middleware: #"
      split($path, part, "/")
      return "request " ($(first + 4) ~ /^\[fill:/ ? "fill " : "") "/" word(part[2]) "/" \
        (part[2] == "api" || part[2] == "render" ? word(part[3]) : "")
    }
    if ($first ~ /^\{/) {
      msg = "-"
      if (match($0, /"logger":"[A-Za-z._]+/)) msg = substr($0, RSTART + 10, RLENGTH - 10)
      return "json " msg
    }
    return word($first) (program == "kernel" ? " " word($(first + 1)) : "")
  }
  {
    iso = $1 ~ /T/
    day = iso ? substr($1, 1, 10) : $1 " " $2
    program = iso ? $3 : $5
    sub(/\[.*/, "", program); sub(/:$/, "", program)
    size = length($0) + 1
    k = program "  " kind(iso ? 4 : 6)
    days[day] += size; daylines[day]++
    programs[program] += size; programlines[program]++
    kinds[k] += size; kindlines[k]++
  }
  END {
    for (d in days) printf "1 day\t%s\t%.1f\t%d\n", d, days[d] / 1048576, daylines[d]
    for (p in programs) printf "2 program\t%s\t%.1f\t%d\n", p, programs[p] / 1048576, programlines[p]
    for (k in kinds) printf "3 kind\t%s\t%.1f\t%d\n", k, kinds[k] / 1048576, kindlines[k]
  }
' $FILES | LC_ALL=C sort -t "$(printf '\t')" -k1,1 -k3,3nr | awk -F '\t' '
  $1 != part { part = $1; n = 0; print "== per " substr(part, 3) ": MB, lines, which" }
  ++n <= 40 { printf "%9.1f %10d  %s\n", $3, $4, $2 }'
echo "== done $(date -u '+%F %T') UTC"
