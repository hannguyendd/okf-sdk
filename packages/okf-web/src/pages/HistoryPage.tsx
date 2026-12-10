import { useState } from "react";
import { Link } from "wouter";
import { Pill, Title } from "../components/Title";
import { Btn } from "../doodle/Btn";
import { ErrorNote, Loading } from "../doodle/Loading";
import { Okie } from "../doodle/Okie";
import { HistoryCall, HistoryFilter } from "../lib/api";
import { useHistory } from "../lib/queries";
import { to } from "../lib/scope";
import { ago, formatDate } from "../lib/time";

/** REST routes under their MCP-style names, so both sources read alike. */
const REST_NAMES: Record<string, string> = {
  "GET /search": "search",
  "GET /concepts/{concept_id:path}": "get",
  "GET /concepts": "list",
  "POST /concepts": "add",
  "PATCH /concepts/{concept_id:path}": "patch",
  "DELETE /concepts/{concept_id:path}": "delete",
  "POST /move": "move",
  "POST /describe": "describe",
  "GET /dirs": "dirs",
  "POST /dirs": "mkdir",
  "POST /reindex": "reindex",
  "GET /index": "read_index",
  "GET /tree": "tree",
  "GET /overview": "overview",
};
export const toolName = (c: Pick<HistoryCall, "source" | "tool">) => (c.source === "rest" ? REST_NAMES[c.tool] ?? c.tool : c.tool);

const SOURCES: { label: string; value: HistoryFilter["source"] }[] = [
  { label: "Everything", value: undefined },
  { label: "Agents (MCP)", value: "mcp" },
  { label: "This portal", value: "rest" },
];

/** One line of arguments: `query="…" · concept_id=a/b`. */
function argLine(args: Record<string, unknown>): string {
  const text = Object.entries(args)
    .map(([k, v]) => `${k}=${JSON.stringify(v)}`)
    .join(" · ");
  return text.length > 160 ? `${text.slice(0, 160)}…` : text;
}

/** The concept a call touched, if it still makes sense to link to it. */
function conceptOf(c: HistoryCall): string | null {
  const name = toolName(c);
  if (!c.ok || name === "delete") return null;
  const id = name === "move" ? c.args.to_concept_id : c.args.concept_id;
  return typeof id === "string" && id ? id : null;
}

/** The workspace's audit trail: every MCP tool call and portal request, newest first. */
export function HistoryPage() {
  const [filter, setFilter] = useState<HistoryFilter>({});
  const { data, error, fetchNextPage, hasNextPage, isFetchingNextPage } = useHistory(filter);
  const calls = data?.pages.flat();

  return (
    <article>
      <Title>History</Title>
      <p className="text-ink/70">
        Every call to this workspace, newest first: tools your agents used over MCP and requests from this portal.
        Arguments are trimmed, results are summed up.
      </p>

      <div className="my-3 flex flex-wrap items-center gap-x-5 gap-y-2 font-head" role="group" aria-label="Filter history">
        {SOURCES.map((s) => (
          <label key={s.label} className="flex items-center gap-1.5">
            <input type="radio" name="history-source" checked={filter.source === s.value}
              onChange={() => setFilter((f) => ({ ...f, source: s.value }))} />
            {s.label}
          </label>
        ))}
        <label className="flex items-center gap-1.5">
          <input type="checkbox" checked={!!filter.errors} onChange={(e) => setFilter((f) => ({ ...f, errors: e.target.checked }))} />
          Only failures
        </label>
      </div>

      {error ? <ErrorNote error={error} /> : !calls ? <Loading label="Opening the notebook…" /> : calls.length === 0 ? (
        <div className="my-6 flex flex-wrap items-center gap-6">
          <Okie pose="asleep" size={180} />
          <p className="max-w-md font-head text-lg">
            {filter.errors || filter.source ? "Nothing like that in the history." : "Nothing in the history yet. Nobody’s asked me anything."}
          </p>
        </div>
      ) : (
        <>
          <ol aria-label="Calls" className="m-0 flex list-none flex-col gap-2 p-0">
            {calls.map((c) => <CallRow key={c.id} call={c} />)}
          </ol>
          {hasNextPage && (
            <div className="my-4">
              <Btn tone="blue" onClick={() => fetchNextPage()} disabled={isFetchingNextPage}>
                {isFetchingNextPage ? "Coming, coming…" : "Older calls"}
              </Btn>
            </div>
          )}
        </>
      )}
    </article>
  );
}

function CallRow({ call: c }: { call: HistoryCall }) {
  const name = toolName(c);
  const concept = conceptOf(c);
  return (
    <li aria-label={`${name} ${c.ok ? "ok" : "failed"}`} className="border-b border-dashed border-ink/20 pb-2">
      <details>
        <summary className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span className={`font-head ${c.ok ? "text-green-700 dark:text-green-400" : "text-red-600"}`} aria-hidden="true">{c.ok ? "✓" : "✗"}</span>
          <span className="font-head text-lg" title={c.tool}>{name}</span>
          <Pill>{c.source === "mcp" ? "MCP" : "portal"}</Pill>
          {concept && <Link href={to.concept(concept)} onClick={(e) => e.stopPropagation()}>{concept}</Link>}
          <span className="ml-auto text-sm text-ink/55" title={formatDate(c.ts) ?? c.ts}>
            {ago(c.ts)} · {c.duration_ms < 10 ? c.duration_ms.toFixed(1) : Math.round(c.duration_ms)} ms
          </span>
        </summary>
        <dl className="mt-2 grid grid-cols-[max-content_1fr] gap-x-4 gap-y-1 text-sm">
          <dt className="font-head">When</dt><dd className="m-0">{formatDate(c.ts) ?? c.ts}</dd>
          <dt className="font-head">Call</dt><dd className="m-0"><code>{c.tool}</code>{c.status !== null && ` → ${c.status}`}</dd>
          {c.client && <><dt className="font-head">Client</dt><dd className="m-0">{c.client}</dd></>}
          <dt className="font-head">Arguments</dt>
          <dd className="m-0"><pre className="m-0 font-mono text-xs whitespace-pre-wrap">{JSON.stringify(c.args, null, 2)}</pre></dd>
          {c.result != null && (
            <>
              <dt className="font-head">Result</dt>
              <dd className="m-0"><pre className="m-0 font-mono text-xs whitespace-pre-wrap">{JSON.stringify(c.result, null, 2)}</pre></dd>
            </>
          )}
        </dl>
      </details>
      {Object.keys(c.args).length > 0 && <p className="m-0 mt-0.5 truncate pl-6 font-mono text-xs text-ink/60">{argLine(c.args)}</p>}
      {!c.ok && c.error && <p className="m-0 pl-6 text-sm text-red-600">{c.error}</p>}
    </li>
  );
}
