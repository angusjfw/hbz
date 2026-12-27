export EDITOR=nvim
export KEYTIMEOUT=1
export LC_ALL=en_GB.UTF-8
export LANG=en_GB.UTF-8

# WSLg supplies the display through its X socket; no need to find the Windows host.
[ -S /tmp/.X11-unix/X0 ] && export DISPLAY=:0

export PATH=/home/linuxbrew/.linuxbrew/bin/:$PATH:$HOME/.local/bin/:$HOME/bin/:$HOME/bin/$(hostname)/:$HOME/scripts/

set bell-style none

# pure prompt
if command -v brew >/dev/null 2>&1; then
  fpath+=("$(brew --prefix)/share/zsh/site-functions")
fi
# pure-prompt's layout differs by version: older npm releases keep the setup
# function under functions/, current ones put it at the package root.
for d in "$HOME/.npm-global/lib/node_modules/pure-prompt" \
         "$HOME/.npm-global/lib/node_modules/pure-prompt/functions"; do
  [ -d "$d" ] && fpath+=("$d")
done
autoload -U promptinit && promptinit
prompt pure

# better completion
autoload -U compinit && compinit
zstyle ':completion:*' menu select matcher-list 'm:{a-zA-Z}={A-Za-z}'

# shared history between all zsh instances
HISTFILE=~/.zsh_history
HISTSIZE=SAVEHIST=100000
setopt sharehistory
setopt extendedhistory
setopt HIST_IGNORE_SPACE
setopt HIST_IGNORE_ALL_DUPS

# syntax highlighting - if not installed by package manager
# source /usr/share/zsh/plugins/zsh-syntax-highlighting/zsh-syntax-highlighting.zsh

# substring search history (load after highlighting)
source "$HOME/.zsh-history-substring-search.zsh"
zmodload zsh/terminfo
bindkey '^[[A' history-substring-search-up
bindkey '^[[B' history-substring-search-down
bindkey -M viins '^[[A' history-substring-search-up
bindkey -M viins '^[[B' history-substring-search-down
bindkey "$terminfo[kcuu1]" history-substring-search-up
bindkey "$terminfo[kcud1]" history-substring-search-down
bindkey -M vicmd 'k' history-substring-search-up
bindkey -M vicmd 'j' history-substring-search-down

# base16 colours
BASE16_SHELL=$HOME/.config/base16-shell/
[ -n "$PS1" ] && [ -s $BASE16_SHELL/profile_helper.sh ] && eval "$($BASE16_SHELL/profile_helper.sh)"

# ls colors
# eval $(dircolors $HOME/.config/dircolors/config)

# record the command line running in each tmux pane, so amx shutdown saves
# what was typed (pipes, wrapper scripts) rather than the process's argv
if [[ -n $TMUX && -n $TMUX_PANE ]]; then
  autoload -Uz add-zsh-hook
  _amx_preexec() {
    local line=${1:-$3}
    [[ $line == *$'\n'* ]] && return  # amx records one line per pane
    tmux set -p -t "$TMUX_PANE" @amx_shell_cmd "$line" 2>/dev/null && _amx_cmd_set=1
  }
  _amx_precmd() {
    [[ -n $_amx_cmd_set ]] || return
    tmux set -pu -t "$TMUX_PANE" @amx_shell_cmd 2>/dev/null
    unset _amx_cmd_set
  }
  add-zsh-hook preexec _amx_preexec
  add-zsh-hook precmd _amx_precmd
fi

# fzf
[ -f ~/.fzf.zsh ] && source ~/.fzf.zsh
export FZF_DEFAULT_COMMAND='ag --hidden --ignore .git -g ""'
export FZF_DEFAULT_OPTS='--color fg+:5,hl+:6'

# ssh keys
export SSH_AUTH_SOCK="$XDG_RUNTIME_DIR/ssh-agent.socket"
export DKR_COMPOSE_PREFIX="SSH_AUTH_SOCK=${SSH_AUTH_SOCK}"

# npm
export PATH=$PATH:$HOME/.npm-global/bin

# z - jump around
source ~/lib/z.sh

export PATH=$PATH:/usr/local/go/bin
export GOPATH=$HOME/go
export PATH=$PATH:$HOME/go/bin

source ~/.zprofile

if [ -f ~/.zworkprofile ]; then
  source ~/.zworkprofile
fi

# local theme overlay, if one is installed
[ -f ~/.config/zsh/theme.zsh ] && source ~/.config/zsh/theme.zsh

# ASDF
export PATH="${ASDF_DATA_DIR:-$HOME/.asdf}/shims:$PATH"
fpath=(${ASDF_DATA_DIR:-$HOME/.asdf}/completions $fpath)
autoload -Uz compinit && compinit

# node via n (installed to ~/.n; outside ~/.asdf so pi's launcher can use it)
export N_PREFIX="$HOME/.n"
[ -d "$N_PREFIX/bin" ] && export PATH="$N_PREFIX/bin:$PATH"

# postgresql (macOS)
[ -d "/opt/homebrew/opt/postgresql@16/bin" ] && export PATH="/opt/homebrew/opt/postgresql@16/bin:$PATH"

autoload -U +X bashcompinit && bashcompinit
command -v terraform >/dev/null 2>&1 && complete -o nospace -C "$(command -v terraform)" terraform

# zsh-vi-mode
if command -v brew >/dev/null 2>&1; then
  source "$(brew --prefix)/opt/zsh-vi-mode/share/zsh-vi-mode/zsh-vi-mode.plugin.zsh"
fi

command -v direnv >/dev/null 2>&1 && eval "$(direnv hook zsh)"

[ -f "$HOME/.local/bin/env" ] && . "$HOME/.local/bin/env"

if command -v wt >/dev/null 2>&1; then eval "$(command wt config shell init zsh)"; fi

export PATH="$PATH:$HOME/.claude/local"

export PYENV_ROOT="$HOME/.pyenv"
command -v pyenv >/dev/null 2>&1 || export PATH="$PYENV_ROOT/bin:$PATH"
command -v pyenv >/dev/null 2>&1 && eval "$(pyenv init -)"

alias ag="ag --hidden"

# Agents started by hand in tmux show on agent-deck as they launch, not at
# their first hook: a folder-trust dialog holds every hook back. The listing
# is taken back if the agent exits before any hook reported.
_agent_listed() {
  if [[ -n $TMUX ]] && (( $+commands[agent-status] )); then
    agent-status start 2>/dev/null
    "$@"; local s=$?
    agent-status unstart 2>/dev/null
    return $s
  fi
  "$@"
}
claude() { _agent_listed command claude "$@"; }
agy() { _agent_listed command agy "$@"; }
# a shell from before pi was a function still has it as an alias, which would
# expand inside the definition on a re-source
unalias pi 2>/dev/null
# pi sessions open a control socket, so other pi sessions can message them.
# The flag goes last: pi's parser takes the token after an extension flag as its value.
pi() { _agent_listed command pi "$@" --session-control; }

# amx: when an agent exits, its pane becomes this shell with the resume command typed
[[ -n $AMX_RESUME ]] && print -z -- "$AMX_RESUME"
unset AMX_RESUME

# zcc: Ctrl-G suggests a command. Last, so it sees every other key binding.
command -v zcc >/dev/null && eval "$(zcc init zsh)"
