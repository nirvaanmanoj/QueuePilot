import { useState } from "react";

const LABELS: Record<string, string> = {
  words: "Words", sentences: "Sentences", reading_minutes: "Minutes to read",
  rows_kept: "Rows kept", duplicates_removed: "Duplicates removed", blank_rows_removed: "Blank rows removed",
  status_code: "Answer code", response_ms: "Answer time (ms)", pages: "Pages", word_count: "Words",
  title: "Title", slept: "Seconds waited", succeeded_on_attempt: "Worked on try number",
};

function Copyable({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
    } catch {
      setCopied(false); // no clipboard access; the text can still be selected
    }
  }
  return (
    <div className="mt-4">
      <pre className="max-h-80 overflow-auto border border-line bg-wash p-3 font-mono text-sm">{text}</pre>
      <button type="button" onClick={copy} className="mt-2 border border-ink px-4 py-1.5 hover:bg-wash">{copied ? "Copied" : "Copy the clean list"}</button>
    </div>
  );
}

/** A finished task's result in words, with the figures below. */
export function Result({ result }: { result: Record<string, unknown> }) {
  const facts = Object.entries(LABELS).filter(([key]) => typeof result[key] === "number" || typeof result[key] === "string");
  const top = Array.isArray(result.top_words) ? (result.top_words as { word: string; times: number }[]) : [];
  const lists = Array.isArray(result.lists) ? (result.lists as { title: string; items: string[] }[]).filter((l) => l.items.length > 0) : [];
  return (
    <div>
      <p className="text-lg">{typeof result.summary === "string" ? result.summary : "Finished."}</p>
      {top.length > 0 && <p className="mt-2 text-soft">Most used: {top.map((t) => `${t.word} (${t.times})`).join(", ")}</p>}
      {lists.length > 0 && (
        <div className="mt-4 flex flex-wrap gap-x-10 gap-y-5">
          {lists.map((l) => (
            <div key={l.title} className="min-w-0">
              <p className="font-semibold">{l.title}</p>
              <ul>{l.items.map((item) => <li key={item} className="break-words">{item}</li>)}</ul>
            </div>
          ))}
        </div>
      )}
      {typeof result.cleaned === "string" && <Copyable text={result.cleaned} />}
      {typeof result.note === "string" && <p className="mt-4 max-w-prose text-soft">{result.note}</p>}
      {typeof result.summary !== "string" && facts.length > 0 && (
        <dl className="mt-2 max-w-md">
          {facts.map(([key, label]) => (
            <div key={key} className="flex justify-between gap-4 py-0.5">
              <dt className="text-soft">{label}</dt><dd className="tabular-nums">{String(result[key])}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}
