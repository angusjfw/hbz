#!/usr/bin/env bash
# Antigravity CLI statusLine.
# Layout: [title] · cwd branch[*][wt] · ctx % [(window)] · [cache % hit] ·
#         [↑in ↓out] · [quota % (reset)] · model effort · [sandbox] · [counts]
#
# Designed to stack cleanly with agy's default status bar (stack_with_default: true)
# or stand alone, surfacing every field agy emits on stdin.

set -u

input=$(cat)
jqr() { printf '%s' "$input" | jq -r "$1 // empty" 2>/dev/null; }

D=$'\033[2m'; B=$'\033[1m'
C=$'\033[36m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; M=$'\033[35m'
RST=$'\033[0m'
DIR=$D
NAME=$B
PREFIX=""
# local theme overlay, if one is installed (falls back to Claude's overlay)
if [ -f "$HOME/.gemini/antigravity-cli/statusline-colours.sh" ]; then
  . "$HOME/.gemini/antigravity-cli/statusline-colours.sh"
elif [ -f "$HOME/.claude/statusline-colours.sh" ]; then
  . "$HOME/.claude/statusline-colours.sh"
fi
SEP="${D} · ${RST}"

# usage level: bold → bold magenta → inverse magenta (matches claude & pi)
level() {
  if   (( $1 >= 90 )); then printf '%s' $'\033[1;7;35m'
  elif (( $1 >= 70 )); then printf '%s' $'\033[1;35m'
  else                      printf '%s' "$B"
  fi
}

fmt_tokens() {
  local n=$1
  if   (( n >= 1000000 )); then awk -v n="$n" 'BEGIN { printf "%.1fM", n / 1000000 }'
  elif (( n >= 10000 ));   then awk -v n="$n" 'BEGIN { printf "%.0fk", n / 1000 }'
  elif (( n >= 1000 ));    then awk -v n="$n" 'BEGIN { printf "%.1fk", n / 1000 }'
  else                          printf '%d' "$n"
  fi
}

title=$(jqr '.conversation_title')
cwd=$(jqr '.workspace.current_dir')
[ -z "$cwd" ] && cwd=$(jqr '.cwd')
disp_cwd=${cwd/#$HOME/\~}

branch=$(jqr '.vcs.branch')
dirty=$(jqr '.vcs.dirty')
if [ -z "$branch" ] && [ -n "$cwd" ]; then
  branch=$(git -C "$cwd" symbolic-ref --short HEAD 2>/dev/null \
        || git -C "$cwd" rev-parse --short HEAD 2>/dev/null)
fi
wt=$(jqr '.workspace.git_worktree')

# context window & token stats
pct=$(jqr '.context_window.used_percentage')
pct=${pct%%.*}
win_size=$(jqr '.context_window.context_window_size')
in_tok=$(jqr '.context_window.total_input_tokens')
out_tok=$(jqr '.context_window.total_output_tokens')
cur_in=$(jqr '.context_window.current_usage.input_tokens')
cur_cr=$(jqr '.context_window.current_usage.cache_read_input_tokens')
cur_cw=$(jqr '.context_window.current_usage.cache_creation_input_tokens')

# quota (when emitted on stdin)
quota_rem=$(jqr '.quota.remaining_percentage')
quota_rem=${quota_rem%%.*}
quota_reset=$(jqr '.quota.reset_countdown')

# model (object or string)
model=$(jqr 'if (.model | type) == "object" then (.model.display_name // .model.id) elif (.model | type) == "string" then .model else empty end')
effort=$(jqr 'if (.model | type) == "object" then .model.effort else empty end')

# agy runtime state
sandbox=$(jqr '.sandbox.enabled')
bg_tasks=$(jqr '.bg_tasks // .task_count')
subagents=$(jqr 'if (.subagents | type) == "array" then (.subagents | length) elif (.subagents | type) == "number" then .subagents else empty end')
artifacts=$(jqr '.artifact_count')

line="${PREFIX}"
[ -n "$title" ] && line+="${NAME}${title}${RST}${SEP}"

line+="${DIR}${disp_cwd}"
if [ -n "$branch" ]; then
  line+=" ${branch}"
  [ "$dirty" = "true" ] && line+="*"
fi
[ -n "$wt" ] && line+=" (${wt})"
line+="${RST}"

# context usage
if [ -n "$pct" ]; then
  line+="${SEP}${D}ctx${RST} $(level "$pct")${pct}%${RST}"
  if [ -n "$win_size" ] && (( win_size > 0 )); then
    line+=" ${D}/$(fmt_tokens "$win_size")${RST}"
  fi
fi

# cache hit ratio from current_usage
if [ -n "$cur_cr" ] || [ -n "$cur_cw" ]; then
  ci=${cur_in:-0}; cr=${cur_cr:-0}; cw=${cur_cw:-0}
  total_prompt=$(( ci + cr + cw ))
  if (( total_prompt > 0 && (cr > 0 || cw > 0) )); then
    hit=$(( cr * 100 / total_prompt ))
    line+="${SEP}${D}cache ${hit}% hit${RST}"
  fi
fi

# cumulative session tokens
tok_seg=""
[ -n "$in_tok" ] && (( in_tok > 0 )) && tok_seg+="↑$(fmt_tokens "$in_tok")"
if [ -n "$out_tok" ] && (( out_tok > 0 )); then
  [ -n "$tok_seg" ] && tok_seg+=" "
  tok_seg+="↓$(fmt_tokens "$out_tok")"
fi
[ -n "$tok_seg" ] && line+="${SEP}${D}${tok_seg}${RST}"

# quota remaining & reset
if [ -n "$quota_rem" ]; then
  quota_used=$(( 100 - quota_rem ))
  qseg="${D}quota${RST} $(level "$quota_used")${quota_rem}%${RST}"
  [ -n "$quota_reset" ] && qseg+=" ${D}(${quota_reset})${RST}"
  line+="${SEP}${qseg}"
fi

# model & effort
if [ -n "$model" ] || [ -n "$effort" ]; then
  line+="${SEP}"
  [ -n "$model" ] && line+="${B}${C}${model}${RST}"
  [ -n "$model" ] && [ -n "$effort" ] && line+=" "
  [ -n "$effort" ] && line+="${C}${effort}${RST}"
fi

# runtime badges (only when active/non-zero)
badges=()
[ "$sandbox" = "true" ] && badges+=("${D}sandbox${RST}")
[ -n "$subagents" ] && (( subagents > 0 )) && badges+=("${M}${subagents} sub${RST}")
[ -n "$bg_tasks" ] && (( bg_tasks > 0 )) && badges+=("${Y}${bg_tasks} bg${RST}")
[ -n "$artifacts" ] && (( artifacts > 0 )) && badges+=("${D}${artifacts} art${RST}")
if (( ${#badges[@]} > 0 )); then
  line+="${SEP}$(IFS=' '; echo "${badges[*]}")"
fi

printf '%s' "$line"
