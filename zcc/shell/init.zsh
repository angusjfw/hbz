# zsh side of zcc, printed by `zcc init zsh`.
#
# While the assistant is off, only the toggle key is bound. Turning it on
# borrows Tab, Up and Down from whatever holds them at that moment; turning it
# off, or running the line, gives them back.

[[ -o interactive ]] || return 0
zmodload zsh/system zsh/datetime zsh/terminfo 2>/dev/null
autoload -Uz add-zle-hook-widget add-zsh-hook

# --- look and keys --------------------------------------------------------------

typeset -g  _zcc_key=@TOGGLE_KEY@
typeset -g  _zcc_deep_key=@DEEP_KEY@
typeset -gi _zcc_deep_on_more=@DEEP_ON_MORE@
typeset -gi _zcc_deep_bg=@DEEP_BG@
typeset -g  _zcc_style=@GHOST_STYLE@
typeset -g  _zcc_note_style=@NOTE_STYLE@
typeset -gi _zcc_delay=@DELAY_MS@
typeset -g  _zcc_mark='✦'      # the assistant is on
typeset -g  _zcc_deep_mark='✧' # deep mode / deep search
typeset -g  _zcc_wait='…'      # it is thinking
typeset -g  _zcc_swap='⇥'      # Tab replaces the line with what follows
typeset -gA _zcc_answers=(1 once 2 always 3 never)
typeset -g  _zcc_choices='[1] just this line  [2] always  [3] never'

# --- state ----------------------------------------------------------------------

typeset -g  _zcc_bin=@BIN@
typeset -g  _zcc_lines=@LINES_DIR@
typeset -g  _zcc_session="$$-$EPOCHSECONDS"
typeset -gi _zcc_count=0

# The line being edited. _zcc_line names its context file, which exists from
# toggling on until the line is run, abandoned or toggled off.
typeset -g  _zcc_line=
typeset -gi _zcc_on=0 _zcc_deep=0 _zcc_req_deep=0 _zcc_has_deep=0 _zcc_used=0 _zcc_declined=0 _zcc_private=0
typeset -g  _zcc_seen= _zcc_accepted=
typeset -ga _zcc_sugs _zcc_sug_deep
typeset -gi _zcc_idx=1 _zcc_more=0 _zcc_drew=0 _zcc_moving=0 _zcc_trapped=0
typeset -g  _zcc_msg= _zcc_ask_what= _zcc_ask_text=
typeset -gA _zcc_borrowed

# The request in flight, and an optional background deep refine.
typeset -g  _zcc_fd= _zcc_pid= _zcc_query=
typeset -g  _zcc_bg_fd= _zcc_bg_pid= _zcc_bg_query=

# The command that is running, and earlier ones this shell ran. Commands kept
# out of history are listed apart, so they can be cut from the pane's text too.
typeset -g  _zcc_run_cmd= _zcc_run_dir=
typeset -ga _zcc_recent _zcc_hidden

# --- requests -------------------------------------------------------------------

_zcc_bg_cancel() {
  if [[ -n $_zcc_bg_fd ]]; then
    zle -F $_zcc_bg_fd 2>/dev/null
    exec {_zcc_bg_fd}<&-
  fi
  [[ -n $_zcc_bg_pid ]] && kill -TERM $_zcc_bg_pid 2>/dev/null
  _zcc_bg_fd= _zcc_bg_pid= _zcc_bg_query=
}

_zcc_cancel() {
  if [[ -n $_zcc_fd ]]; then
    zle -F $_zcc_fd 2>/dev/null
    exec {_zcc_fd}<&-
  fi
  [[ -n $_zcc_pid ]] && kill -TERM $_zcc_pid 2>/dev/null
  _zcc_fd= _zcc_pid=
  _zcc_bg_cancel
}

# The line goes over a pipe, never in argv, where `ps` would show it.
_zcc_request() {
  local delay=$1 item
  _zcc_cancel
  _zcc_query=$BUFFER _zcc_msg= _zcc_ask_what=
  _zcc_req_deep=$(( _zcc_deep || (_zcc_more && _zcc_deep_on_more) ))
  local -a fields=(
    "line=$_zcc_line" "cwd=$PWD" "buffer=$BUFFER" "accepted=$_zcc_accepted"
    "histfile=$HISTFILE" "pane=$TMUX_PANE" "delay=$delay" "more=$_zcc_more"
    "deep=$_zcc_req_deep"
  )
  for item in "${_zcc_recent[@]}"; do fields+=("recent=$item"); done
  for item in "${_zcc_hidden[@]}"; do fields+=("hidden=$item"); done
  exec {_zcc_fd}< <(
    print -r -- $sysparams[pid]
    exec $_zcc_bin suggest < <(print -rN -- "${fields[@]}") 2>/dev/null
  )
  IFS= read -r -u $_zcc_fd _zcc_pid
  zle -Fw $_zcc_fd _zcc_ready
}

_zcc_bg_request() {
  local item
  _zcc_bg_cancel
  _zcc_bg_query=$BUFFER
  local -a fields=(
    "line=$_zcc_line" "cwd=$PWD" "buffer=$BUFFER" "accepted=$_zcc_accepted"
    "histfile=$HISTFILE" "pane=$TMUX_PANE" "delay=0" "more=0"
    "deep=1" "refine=1"
  )
  for item in "${_zcc_recent[@]}"; do fields+=("recent=$item"); done
  for item in "${_zcc_hidden[@]}"; do fields+=("hidden=$item"); done
  exec {_zcc_bg_fd}< <(
    print -r -- $sysparams[pid]
    exec $_zcc_bin suggest < <(print -rN -- "${fields[@]}") 2>/dev/null
  )
  IFS= read -r -u $_zcc_bg_fd _zcc_bg_pid
  zle -Fw $_zcc_bg_fd _zcc_bg_ready
}

# The reply is NUL-terminated records: "ok" and the suggestions, "say" and a
# message, "ask" with a permission and its question, or "err" and what failed.
_zcc_ready() {
  emulate -L zsh
  local fd=$1 chunk= out= r
  if [[ $fd != $_zcc_fd ]]; then
    zle -F $fd 2>/dev/null
    return 0
  fi
  while sysread -i $fd chunk; do out+=$chunk; done
  zle -F $fd
  exec {_zcc_fd}<&-
  _zcc_fd= _zcc_pid=

  local -a records=("${(@0)out}")
  records[-1]=()
  local kind=$records[1]
  (( $#records )) && shift records
  local -i more=$_zcc_more req_deep=$_zcc_req_deep
  _zcc_more=0
  [[ $BUFFER == "$_zcc_query" ]] || return 0

  case $kind in
    ok)
      if (( ! $#records )); then
        _zcc_msg=${${more:#0}:+no more suggestions}
        : ${_zcc_msg:=no suggestion}
      elif (( more )); then
        _zcc_sugs+=("${records[@]}")
        for r in "${records[@]}"; do _zcc_sug_deep+=($req_deep); done
        (( req_deep )) && _zcc_has_deep=1
        (( _zcc_idx++ ))
      else
        _zcc_sugs=("${records[@]}") _zcc_sug_deep=() _zcc_idx=1 _zcc_has_deep=$req_deep
        for r in "${records[@]}"; do _zcc_sug_deep+=($req_deep); done
        if (( _zcc_deep_bg && ! req_deep )); then
          _zcc_bg_request
        fi
      fi ;;
    say) _zcc_msg=$records[1] ;;
    ask) _zcc_ask_what=$records[1] _zcc_ask_text=$records[2]
         _zcc_msg="$_zcc_ask_text  $_zcc_swap to answer" ;;
    *)   _zcc_msg=${records[1]:-no reply} ;;
  esac
  _zcc_render
  zle -R
}

# Background deep refine: append distinct suggestions without replacing slot 1.
_zcc_bg_ready() {
  emulate -L zsh
  local fd=$1 chunk= out= r
  if [[ $fd != $_zcc_bg_fd ]]; then
    zle -F $fd 2>/dev/null
    return 0
  fi
  while sysread -i $fd chunk; do out+=$chunk; done
  zle -F $fd
  exec {_zcc_bg_fd}<&-
  _zcc_bg_fd= _zcc_bg_pid=

  local -a records=("${(@0)out}")
  records[-1]=()
  local kind=$records[1]
  (( $#records )) && shift records
  if (( _zcc_on )) && [[ $BUFFER == "$_zcc_bg_query" && $kind == ok ]]; then
    for r in "${records[@]}"; do
      if (( ! ${_zcc_sugs[(Ie)$r]} )); then
        _zcc_sugs+=("$r")
        _zcc_sug_deep+=(1)
        _zcc_has_deep=1
      fi
    done
  fi
  _zcc_render
  zle -R
}

# --- display -------------------------------------------------------------------

_zcc_render() {
  emulate -L zsh
  region_highlight=("${(@)region_highlight:#*memo=zcc}")
  if (( ! _zcc_on )); then
    (( _zcc_drew )) && POSTDISPLAY=
    _zcc_drew=0
    return 0
  fi
  local mark=$_zcc_mark
  (( _zcc_deep || _zcc_req_deep )) && mark=$_zcc_deep_mark
  local ghost= note= sug=
  if (( $#_zcc_sugs )); then
    sug=$_zcc_sugs[_zcc_idx]
    if [[ ${sug[1,$#BUFFER]} == "$BUFFER" ]]; then
      ghost=${sug[$#BUFFER+1,-1]}
    else
      ghost="  $_zcc_swap $sug"
    fi
    (( $#_zcc_sugs > 1 )) && note="  $_zcc_idx/$#_zcc_sugs"
    if [[ -n $_zcc_bg_fd ]]; then
      note+="  $_zcc_deep_mark $_zcc_wait"
    elif [[ -z $_zcc_fd && -z $_zcc_msg ]] && (( _zcc_sug_deep[_zcc_idx] || _zcc_deep || _zcc_has_deep )); then
      note+="  $_zcc_deep_mark"
    fi
  fi
  if [[ -n $_zcc_msg ]]; then
    note+="  $mark $_zcc_msg"
  elif [[ -n $_zcc_fd ]]; then
    note+="  $mark $_zcc_wait"
  elif (( ! $#_zcc_sugs )); then
    note+="  $mark"
  fi
  POSTDISPLAY=$ghost$note
  _zcc_drew=1
  local -i from=$#BUFFER mid=$(( $#BUFFER + $#ghost ))
  [[ -n $ghost ]] && region_highlight+=("$from $mid $_zcc_style memo=zcc")
  [[ -n $note ]] && region_highlight+=("$mid $(( mid + $#note )) $_zcc_note_style memo=zcc")
  return 0
}

# Returns 0 whatever happens: a failure here would skip the hooks after it.
_zcc_pre_redraw() {
  (( _zcc_on || _zcc_drew )) || return 0
  if (( _zcc_on && ! _zcc_moving )) && [[ $BUFFER != "$_zcc_seen" ]]; then
    _zcc_seen=$BUFFER
    _zcc_changed
  fi
  _zcc_render
  return 0
}

_zcc_clear() {
  _zcc_sugs=() _zcc_sug_deep=() _zcc_idx=1 _zcc_more=0 _zcc_req_deep=0 _zcc_has_deep=0 _zcc_msg= _zcc_ask_what=
}

_zcc_changed() {
  # Typing along the ghost text keeps it, with nothing new to ask.
  if (( $#_zcc_sugs )) && [[ -z $_zcc_fd ]]; then
    local sug=$_zcc_sugs[_zcc_idx]
    local -i was_deep=${_zcc_sug_deep[_zcc_idx]:-0}
    if (( $#BUFFER > $#_zcc_query && $#sug > $#BUFFER )) &&
       [[ ${sug[1,$#BUFFER]} == "$BUFFER" ]]; then
      _zcc_bg_cancel
      _zcc_sugs=("$sug") _zcc_sug_deep=($was_deep) _zcc_idx=1 _zcc_has_deep=$was_deep _zcc_msg= _zcc_query=$BUFFER
      return
    fi
  fi
  _zcc_cancel
  _zcc_clear
  if [[ -z ${BUFFER//[[:space:]]/} ]]; then
    _zcc_accepted=
    return
  fi
  _zcc_request $_zcc_delay
}

# --- borrowed keys ---------------------------------------------------------------

_zcc_borrow() {
  local map key was widget
  local -A want=($'\t' _zcc_tab)
  for key in $'\e[A' $'\eOA' "$terminfo[kcuu1]"; do [[ -n $key ]] && want[$key]=_zcc_up; done
  for key in $'\e[B' $'\eOB' "$terminfo[kcud1]"; do [[ -n $key ]] && want[$key]=_zcc_down; done
  _zcc_borrowed=()
  for map in viins vicmd emacs; do
    for key widget in "${(@kv)want}"; do
      was=$(bindkey -M $map -- "$key" 2>/dev/null)
      # A key that types a string stays as it is.
      [[ $was == *\" ]] && continue
      _zcc_borrowed[$map:$key]=${was##* }
      bindkey -M $map -- "$key" $widget
    done
  done
}

_zcc_give_back() {
  local id map key widget
  for id widget in "${(@kv)_zcc_borrowed}"; do
    map=${id%%:*} key=${id#*:}
    # A key someone else has bound meanwhile is theirs.
    [[ "$(bindkey -M $map -- "$key" 2>/dev/null)" == *' _zcc_'(tab|up|down) ]] || continue
    if [[ -z $widget || $widget == undefined-key ]]; then
      bindkey -M $map -r -- "$key"
    else
      bindkey -M $map -- "$key" $widget
    fi
  done
  _zcc_borrowed=()
}

# What the pressed key did before it was borrowed. -w gives the widget its own
# $WIDGET, which history-substring-search-down looks at.
_zcc_native() {
  local map=$KEYMAP id
  if [[ $map == main ]]; then
    [[ "$(bindkey -lL main)" == *emacs* ]] && map=emacs || map=viins
  fi
  id=$map:$KEYS
  local widget=${_zcc_borrowed[$id]}
  [[ -n $widget && $widget != undefined-key ]] && zle $widget -w
  return 0
}

# Moving through history is not typing: don't ask about each line passed. The
# widget may redraw before it returns, so the hook is told to look away.
_zcc_native_history() {
  _zcc_cancel
  _zcc_clear
  _zcc_render
  _zcc_moving=1
  _zcc_native
  _zcc_moving=0
  _zcc_seen=$BUFFER
}

_zcc_tab() {
  if [[ -n $_zcc_ask_what ]]; then
    _zcc_question "$_zcc_ask_what" "$_zcc_ask_text"
    _zcc_clear
    _zcc_request 0
  elif (( $#_zcc_sugs )); then
    _zcc_cancel
    _zcc_accepted=$_zcc_sugs[_zcc_idx]
    BUFFER=$_zcc_accepted CURSOR=$#_zcc_accepted
    _zcc_clear
    _zcc_seen=$BUFFER
  else
    _zcc_native
  fi
  return 0
}

_zcc_up() {
  if (( ! $#_zcc_sugs )); then
    _zcc_native_history
  elif (( _zcc_idx < $#_zcc_sugs )); then
    _zcc_msg=
    (( _zcc_idx++ ))
  elif [[ -z $_zcc_fd && $BUFFER == "$_zcc_query" ]]; then
    _zcc_more=1
    _zcc_request 0
  fi
  return 0
}

_zcc_down() {
  if (( ! $#_zcc_sugs )); then
    _zcc_native_history
  else
    _zcc_msg=
    (( _zcc_idx > 1 )) && (( _zcc_idx-- ))
  fi
  return 0
}

# --- questions -------------------------------------------------------------------

# Only an answer key pressed after the question is shown counts. Anything typed
# before it, or instead of an answer, goes back to the line. Returns 1 when
# there was no answer.
_zcc_question() {
  local what=$1 text=$2 early= key=
  while read -t 0 -k 1 key; do early+=$key; done
  _zcc_msg="$text  $_zcc_choices"
  _zcc_render
  zle -R
  key=
  read -k 1 key
  _zcc_msg=
  local answer=${_zcc_answers[$key]}
  if [[ -n $answer ]]; then
    $_zcc_bin answer --line "$_zcc_line" -- "$what" $answer &>/dev/null </dev/null
  elif [[ $key == [[:print:]] ]]; then
    early+=$key
  else
    # The rest of an arrow key or a paste.
    while read -t 0 -k 1 key; do :; done
  fi
  [[ -n $early ]] && zle -U -- "$early"
  [[ -n $answer ]]
}

# --- on and off ------------------------------------------------------------------

_zcc_drop_line() {
  [[ -n $_zcc_line ]] && command rm -f -- "$_zcc_lines/$_zcc_line"
  _zcc_line=
}

_zcc_off() {
  _zcc_cancel
  _zcc_give_back
  _zcc_clear
  _zcc_on=0 _zcc_deep=0
  _zcc_untrap
}

_zcc_on_start() {
  local -i deep=$1
  _zcc_drop_line
  # A new ID each time, so a request killed a moment ago can't write to it.
  _zcc_line=$_zcc_session-$(( ++_zcc_count ))
  _zcc_on=1 _zcc_deep=$deep _zcc_declined=0 _zcc_accepted= _zcc_seen=$BUFFER
  _zcc_clear
  _zcc_borrow
  _zcc_trap
  local what text
  local -a questions=("${(@0)$($_zcc_bin begin --line $_zcc_line --cwd "$PWD" --pane "$TMUX_PANE" 2>/dev/null </dev/null)}")
  for what text in "${questions[@]}"; do
    [[ -n $what ]] || continue
    _zcc_question "$what" "$text" || break
  done
  [[ -n ${BUFFER//[[:space:]]/} ]] && _zcc_request 0
}

_zcc_toggle() {
  # Not in vared or select, where the buffer isn't a command.
  [[ $CONTEXT == (start|cont) ]] || return 0
  if (( _zcc_on )); then
    # Turned off by hand: this line isn't to be recorded.
    _zcc_off
    _zcc_drop_line
    _zcc_used=0 _zcc_declined=1 _zcc_accepted=
    return 0
  fi
  _zcc_on_start 0
  return 0
}

_zcc_deep_toggle() {
  [[ $CONTEXT == (start|cont) ]] || return 0
  if (( ! _zcc_on )); then
    _zcc_on_start 1
    return 0
  fi
  if (( _zcc_deep )); then
    _zcc_deep=0
    _zcc_render
    return 0
  fi
  _zcc_deep=1
  _zcc_cancel
  _zcc_clear
  [[ -n ${BUFFER//[[:space:]]/} ]] && _zcc_request 0
  _zcc_render
  return 0
}

# Ctrl-C leaves the line on screen, so take the ghost text off it first. A
# TRAPINT function of the user's still runs; a `trap` on INT is left alone.
_zcc_trap() {
  if (( ${+functions[TRAPINT]} )); then
    functions[_zcc_users_trap]=$functions[TRAPINT]
  elif [[ -n ${(M)${(f)"$(trap)"}:#*INT} ]]; then
    return
  fi
  TRAPINT() {
    zle && zle _zcc_wipe
    (( ${+functions[_zcc_users_trap]} )) || return $(( 128 + $1 ))
    _zcc_users_trap "$@"
    return $?
  }
  _zcc_trapped=1
}

_zcc_untrap() {
  (( _zcc_trapped )) || return 0
  _zcc_trapped=0
  if (( ${+functions[_zcc_users_trap]} )); then
    functions[TRAPINT]=$functions[_zcc_users_trap]
    unfunction _zcc_users_trap
  else
    unfunction TRAPINT
  fi
}

_zcc_wipe() {
  POSTDISPLAY=
  region_highlight=("${(@)region_highlight:#*memo=zcc}")
  _zcc_drew=0
  zle -R
}

_zcc_line_init() {
  [[ $CONTEXT == start ]] || return 0
  # Ctrl-C leaves a line without finishing it.
  (( _zcc_on )) && _zcc_off
  _zcc_drop_line
  _zcc_used=0 _zcc_declined=0 _zcc_private=0 _zcc_drew=0 _zcc_accepted=
  return 0
}

_zcc_line_finish() {
  [[ $CONTEXT == (start|cont) ]] || return 0
  [[ $CONTEXT == start && $BUFFER == [[:space:]]* ]] && _zcc_private=1
  if (( _zcc_on )); then
    _zcc_used=1
    _zcc_off
    _zcc_render
  fi
  return 0
}

# --- what ran ----------------------------------------------------------------------

_zcc_preexec() {
  _zcc_run_cmd=${1:-$3} _zcc_run_dir=$PWD
}

_zcc_precmd() {
  local code=$?
  [[ -n $_zcc_run_cmd ]] || return 0
  local cmd=$_zcc_run_cmd
  _zcc_run_cmd=
  if (( _zcc_private || _zcc_declined )); then
    _zcc_hidden+=("$cmd")
    (( $#_zcc_hidden > 50 )) && shift _zcc_hidden
    return 0
  fi
  _zcc_recent+=("$code"$'\t'"$cmd")
  (( $#_zcc_recent > 5 )) && shift _zcc_recent
  if (( _zcc_used )) && [[ -n $_zcc_line ]]; then
    # The context file is now this process's to read and delete.
    ( print -rN -- "line=$_zcc_line" "session=$_zcc_session" "cwd=$_zcc_run_dir" \
        "status=$code" "command=$cmd" "accepted=$_zcc_accepted" \
        | $_zcc_bin finish &>/dev/null & )
    _zcc_line=
  fi
  return 0
}

_zcc_exit() {
  _zcc_cancel
  _zcc_drop_line
}

# `zcc recording off --session` needs to know which session it is in.
zcc() { ZCC_SESSION=$_zcc_session $_zcc_bin "$@"; }

# --- setup -------------------------------------------------------------------------

_zcc_bind() {
  local map
  for map in viins vicmd emacs; do
    bindkey -M $map -- "$_zcc_key" _zcc_toggle
    [[ -n $_zcc_deep_key ]] && bindkey -M $map -- "$_zcc_deep_key" _zcc_deep_toggle
  done
}

zle -N _zcc_toggle
zle -N _zcc_deep_toggle
zle -N _zcc_tab
zle -N _zcc_up
zle -N _zcc_down
zle -N _zcc_ready
zle -N _zcc_bg_ready
zle -N _zcc_wipe
add-zle-hook-widget line-pre-redraw _zcc_pre_redraw
add-zle-hook-widget line-init _zcc_line_init
add-zle-hook-widget line-finish _zcc_line_finish
add-zsh-hook preexec _zcc_preexec
add-zsh-hook precmd _zcc_precmd
add-zsh-hook zshexit _zcc_exit

_zcc_bind
# zsh-vi-mode rebuilds the keymaps at the first prompt.
(( ${+functions[zvm_init]} )) && zvm_after_init_commands+=(_zcc_bind)
true
