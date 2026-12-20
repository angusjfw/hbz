/**
 * Two-line footer. The first line follows the Claude Code status line
 * (claude/hooks/statusline.sh): [name] · cwd branch · ctx % · [cache] ·
 * [cost] · model thinking. Pi has no cache expiry, so the cache segment shows
 * the session hit ratio alone. The second line keeps the rest of pi's own
 * footer: context window, auto-compaction, token stats, extension statuses.
 */

import { readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { truncateToWidth } from "@earendil-works/pi-tui";

const D = "\x1b[2m";
const B = "\x1b[1m";
const C = "\x1b[36m";
const RST = "\x1b[0m";
const SEP = `${D} · ${RST}`;

// usage level: bold → bold magenta → inverse magenta, as in the Claude status line
const level = (pct: number) => (pct >= 90 ? "\x1b[1;7;35m" : pct >= 70 ? "\x1b[1;35m" : B);

const fmt = (n: number) =>
	n < 1000 ? `${n}` : n < 10_000 ? `${(n / 1000).toFixed(1)}k` : n < 1e6 ? `${Math.round(n / 1000)}k` : `${(n / 1e6).toFixed(1)}M`;

type Usage = { input: number; output: number; cacheRead: number; cacheWrite: number; cost: { total: number } };

const autoCompact = () => {
	try {
		const settings = JSON.parse(readFileSync(join(homedir(), ".pi/agent/settings.json"), "utf8"));
		return settings.compaction?.enabled !== false;
	} catch {
		return true;
	}
};

export default function (pi: ExtensionAPI) {
	pi.on("session_start", (_e, ctx) => {
		if (ctx.mode !== "tui") return;
		const auto = autoCompact() ? " (auto)" : "";

		ctx.ui.setFooter((tui, _theme, footerData) => {
			const unsub = footerData.onBranchChange(() => tui.requestRender());
			return {
				dispose: unsub,
				invalidate() {},
				render(width: number): string[] {
					// same accounting as pi's footer: every entry that carries usage
					const t = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, cost: 0 };
					const add = (u: Usage | undefined) => {
						if (!u) return;
						t.input += u.input;
						t.output += u.output;
						t.cacheRead += u.cacheRead;
						t.cacheWrite += u.cacheWrite;
						t.cost += u.cost?.total ?? 0;
					};
					for (const e of ctx.sessionManager.getEntries() as any[]) {
						if (e.type === "usage") add(e.usage);
						else if (e.type === "message" && (e.message.role === "assistant" || e.message.role === "toolResult"))
							add(e.message.usage);
						else if (e.type === "branch_summary" || e.type === "compaction") add(e.usage);
					}

					const top: string[] = [];
					const name = pi.getSessionName();
					if (name) top.push(`${B}${name}${RST}`);

					const home = process.env.HOME ?? "";
					const cwd = home && ctx.cwd.startsWith(home) ? `~${ctx.cwd.slice(home.length)}` : ctx.cwd;
					const branch = footerData.getGitBranch();
					top.push(`${D}${cwd}${branch ? ` ${branch}` : ""}${RST}`);

					const usage = ctx.getContextUsage();
					const pct = usage?.percent;
					top.push(`${D}ctx${RST} ${pct == null ? "?" : `${level(pct)}${Math.round(pct)}%`}${RST}`);

					const prompt = t.input + t.cacheRead + t.cacheWrite;
					if ((t.cacheRead || t.cacheWrite) && prompt > 0)
						top.push(`${D}cache ${Math.round((t.cacheRead / prompt) * 100)}% hit${RST}`);

					if (t.cost) top.push(`${D}$${t.cost.toFixed(2)}${RST}`);

					if (ctx.model) {
						let model = `${D}${ctx.model.provider}/${RST}${B}${C}${ctx.model.id}${RST}`;
						if (ctx.model.reasoning && ctx.thinkingLevel) model += ` ${C}${ctx.thinkingLevel}${RST}`;
						top.push(model);
					}

					const window = usage?.contextWindow ?? ctx.model?.contextWindow ?? 0;
					const bottom = [`${D}${fmt(window)} window${auto}${RST}`];
					const stats: string[] = [];
					if (t.input) stats.push(`↑${fmt(t.input)}`);
					if (t.output) stats.push(`↓${fmt(t.output)}`);
					if (t.cacheRead) stats.push(`R${fmt(t.cacheRead)}`);
					if (t.cacheWrite) stats.push(`W${fmt(t.cacheWrite)}`);
					if (stats.length) bottom.push(`${D}${stats.join(" ")}${RST}`);

					for (const text of footerData.getExtensionStatuses().values()) bottom.push(text);

					return [truncateToWidth(top.join(SEP), width), truncateToWidth(bottom.join(SEP), width)];
				},
			};
		});
	});
}
