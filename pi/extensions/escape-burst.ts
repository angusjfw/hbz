/**
 * Escape bursts in the prompt: a single Escape stays with pi-vim (leave
 * insert, clear a pending motion, exit visual), a double Escape runs Pi's
 * interrupt (stop the run, cancel retry or compaction), and a triple Escape
 * runs Pi's double-Escape action (the session tree by default).
 *
 * pi-vim is a package and installs its editor after local extensions, so poll
 * for its factory and wrap it. The wrapper counts every raw Escape and mutes
 * the editor's per-key onEscape; the captured Pi handler runs on press 2 and 3.
 * Because the capture goes through defaultEditor.onEscape at call time, Pi's
 * temporary Escape handlers (retry, compaction) still work.
 */

import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { matchesKey } from "@earendil-works/pi-tui";

const BURST_MS = 500;
const WRAP_TIMEOUT_MS = 4000;

type EscapeAwareEditor = {
	handleInput(data: string): void;
	onEscape?: () => void;
};

const wrapped = new WeakSet<object>();

export default function (pi: ExtensionAPI) {
	let cleanup: (() => void) | undefined;

	pi.on("session_shutdown", () => {
		cleanup?.();
		cleanup = undefined;
	});

	pi.on("session_start", (_event, ctx) => {
		cleanup?.();
		const before = ctx.ui.getEditorComponent();
		const startedAt = Date.now();
		let cancelled = false;
		let timer: ReturnType<typeof setTimeout> | undefined;

		const stop = () => {
			cancelled = true;
			if (timer) clearTimeout(timer);
			timer = undefined;
		};
		cleanup = stop;

		const wrap = (factory: NonNullable<ReturnType<typeof ctx.ui.getEditorComponent>>) => {
			ctx.ui.setEditorComponent((tui, theme, keybindings) => {
				const editor = factory(tui, theme, keybindings) as unknown as EscapeAwareEditor;
				if (wrapped.has(editor)) return editor as unknown as ReturnType<typeof factory>;
				wrapped.add(editor);
				let count = 0;
				let last = 0;
				let burstTimer: ReturnType<typeof setTimeout> | undefined;
				let defaultOnEscape: (() => void) | undefined;

				// setCustomEditorComponent wires onEscape just after this factory
				// returns; capture that handler and mute the per-key one.
				queueMicrotask(() => {
					defaultOnEscape = editor.onEscape;
					editor.onEscape = () => {};
				});

				const original = editor.handleInput.bind(editor);
				editor.handleInput = (data: string) => {
					if (!matchesKey(data, "escape")) {
						original(data);
						return;
					}
					const now = Date.now();
					if (now - last > BURST_MS) count = 0;
					last = now;
					count += 1;
					if (burstTimer) clearTimeout(burstTimer);
					burstTimer = setTimeout(() => {
						count = 0;
					}, BURST_MS);
					burstTimer.unref?.();

					original(data);
					if (count === 2) {
						defaultOnEscape?.();
					} else if (count >= 3) {
						count = 0;
						defaultOnEscape?.();
					}
				};
				return editor as unknown as ReturnType<typeof factory>;
			});
		};

		const poll = () => {
			if (cancelled) return;
			const current = ctx.ui.getEditorComponent();
			if (current && current !== before) {
				wrap(current);
				return;
			}
			if (Date.now() - startedAt > WRAP_TIMEOUT_MS) return;
			timer = setTimeout(poll, 20);
			timer.unref?.();
		};
		poll();
	});
}
