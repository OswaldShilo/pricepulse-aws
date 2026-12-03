"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { isDemo } from "@/lib/config";
import type { AssistantReply } from "@/lib/api/types";

const SUGGESTIONS = ["How are sales today?", "What should I reorder?", "Top sellers today", "Which category leads?", "Are we priced above competitors?"];

type Msg = { role: "user"; text: string } | { role: "assistant"; reply: AssistantReply } | { role: "wait" } | { role: "error"; text: string };

export function AskPanel({ storeId }: { storeId: string }) {
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [q, setQ] = useState("");
  const box = useRef<HTMLDivElement>(null);
  const busy = msgs.at(-1)?.role === "wait";

  // A fresh conversation per store, opened with one worked example.
  useEffect(() => {
    let live = true;
    const first = SUGGESTIONS[0];
    setMsgs([{ role: "user", text: first }, { role: "wait" }]);
    api.askAssistant(storeId, first).then(
      (reply) => live && setMsgs([{ role: "user", text: first }, { role: "assistant", reply }]),
      (e) => live && setMsgs([{ role: "user", text: first }, { role: "error", text: String(e?.message ?? e) }]),
    );
    return () => {
      live = false;
    };
  }, [storeId]);

  useEffect(() => {
    box.current?.scrollTo({ top: box.current.scrollHeight });
  }, [msgs]);

  async function ask(question: string) {
    if (!question.trim() || busy) return;
    setMsgs((m) => [...m, { role: "user", text: question }, { role: "wait" }]);
    try {
      const reply = await api.askAssistant(storeId, question);
      setMsgs((m) => [...m.slice(0, -1), { role: "assistant", reply }]);
    } catch (e) {
      setMsgs((m) => [...m.slice(0, -1), { role: "error", text: e instanceof Error ? e.message : String(e) }]);
    }
  }

  return (
    <div className="grid grid-rows-[auto_minmax(0,1fr)_auto] overflow-hidden rounded-[14px] border border-line bg-panel">
      <div className="flex flex-wrap items-baseline justify-between gap-2.5 border-b border-line bg-sub px-[18px] pt-4 pb-3">
        <div>
          <h2>Ask PricePulse</h2>
          <span className="text-[13px] text-mute">Ask about your store in plain English. Answers will come from Amazon Bedrock using warehouse data.</span>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {[`Store ${storeId}`, "pricepulse_gold", isDemo ? "Bedrock: not connected" : "Bedrock"].map((t) => (
            <span key={t} className="rounded-full border border-line bg-sub px-[9px] py-0.5 text-xs text-mute">{t}</span>
          ))}
        </div>
      </div>

      <div ref={box} className="flex max-h-[360px] min-h-[140px] flex-col gap-3 overflow-y-auto px-[18px] py-4" aria-live="polite">
        {msgs.map((m, i) =>
          m.role === "user" ? (
            <div key={i} className="pop max-w-[min(680px,88%)] self-end rounded-[14px] rounded-br-[4px] bg-ink px-3.5 py-2.5 text-tag">{m.text}</div>
          ) : (
            <div key={i} className={`pop max-w-[min(680px,88%)] self-start rounded-[14px] rounded-bl-[4px] border border-line bg-sub px-3.5 py-2.5 ${m.role === "wait" ? "italic text-mute" : ""} ${m.role === "error" ? "text-red" : ""}`}>
              {m.role === "wait" && "Thinking…"}
              {m.role === "error" && `Sorry, that failed: ${m.text}`}
              {m.role === "assistant" && (
                <>
                  {m.reply.answer}
                  <small className="mt-1.5 block text-xs text-mute">Context: {m.reply.sources.join(" · ")}</small>
                </>
              )}
            </div>
          ),
        )}
      </div>

      <div className="flex flex-col gap-2.5 border-t border-line px-3.5 py-3">
        <div className="flex gap-2 overflow-x-auto pb-0.5">
          {SUGGESTIONS.map((s) => (
            <button key={s} type="button" disabled={busy} onClick={() => ask(s)} className="min-h-9 flex-none whitespace-nowrap rounded-full border border-line bg-panel px-3 py-1.5 text-[13px] hover:border-mark hover:bg-sub">
              {s}
            </button>
          ))}
        </div>
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            ask(q.trim());
            setQ("");
          }}
        >
          <input type="text" value={q} onChange={(e) => setQ(e.target.value)} placeholder="e.g. Which products should I reorder this week?" autoComplete="off" aria-label="Ask a question" className="field flex-1" />
          <button className="btn btn-pri" type="submit" disabled={busy || !q.trim()}>Ask</button>
        </form>
      </div>
    </div>
  );
}
