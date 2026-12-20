/**
 * Names an unnamed session after its first prompt, like Claude Code's
 * ai-title: a short title from the session's model, stored as the session
 * display name so the footer, terminal title and session picker show it.
 * Sessions that already have a name (amx spawn's --name, /name) are left
 * alone; headless subagent runs are skipped.
 */

import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

const titlePrompt = (message: string) =>
	[
		"Write a 2-5 word title for a coding session whose first user message is below.",
		"Reply with only the title: no quotes, no trailing punctuation.",
		"",
		"<message>",
		message.slice(0, 4000),
		"</message>",
	].join("\n");

const clean = (text: string) =>
	text
		.split("\n")[0]
		.trim()
		.replace(/^[#"`'*\s]+|[#"`'*\s]+$/g, "")
		.replace(/[.;:,!?]+$/, "")
		.replace(/\s+/g, " ")
		.slice(0, 64)
		.trim();

export default function (pi: ExtensionAPI) {
	const tried = new Set<string>();

	const generate = async (prompt: string, ctx: ExtensionContext) => {
		const id = ctx.sessionManager.getSessionId();
		const model = ctx.model;
		if (!model) return;
		try {
			const res = await ctx.modelRegistry.complete(
				model,
				{ messages: [{ role: "user", content: [{ type: "text", text: titlePrompt(prompt) }], timestamp: Date.now() }] },
				model.reasoning ? { reasoning: "off" } : {},
			);
			if (res.stopReason === "error") return;
			const raw = res.content
				.filter((c): c is { type: "text"; text: string } => c.type === "text")
				.map((c) => c.text)
				.join("\n");
			const title = clean(raw);
			// a /name or another writer won while the title was generated
			if (!title || ctx.sessionManager.getSessionId() !== id || pi.getSessionName()) return;
			pi.setSessionName(title);
		} catch {
			// naming is decoration: never interrupt the turn
		}
	};

	pi.on("before_agent_start", (event, ctx) => {
		if (ctx.mode !== "tui" || event.messageType !== "user") return;
		if (pi.getSessionName()) return;
		const prompt = (event.prompt ?? "").trim();
		if (!prompt || prompt.startsWith("/")) return;
		const id = ctx.sessionManager.getSessionId();
		if (tried.has(id)) return;
		tried.add(id);
		void generate(prompt, ctx);
	});
}
