// A cycle's whole decision loop as a chat (D-047): the prompt Kelly's code wrote, then the
// agent thinking, writing and calling tools, each tool's answer folded under its call,
// and the risk engine's verdict on each submission. Plain <details>, no JavaScript.
import KellyAvatar from "@/components/KellyAvatar";

// Mistral's JSON, as the journal keeps it (backend/src/kelly/llm.py, transcript).
type Chunk =
  | { type: "text"; text: string }
  | { type: "thinking"; thinking: { type: "text"; text: string }[] };
type ToolCall = { id: string; function: { name: string; arguments: string } };
type Message =
  | {
      role: "assistant";
      content: string | Chunk[] | null;
      tool_calls?: ToolCall[] | null;
    }
  | { role: "tool"; name: string; tool_call_id: string; content: string }
  | { role: "user"; content: string };

export default function Conversation({
  prompt,
  transcript,
}: {
  prompt: string | null | undefined;
  transcript: Message[];
}) {
  // A tool's answer is shown under the call it answers, matched by the call's id.
  const answers = new Map(
    transcript.flatMap((m) =>
      m.role === "tool" ? [[m.tool_call_id, m] as const] : [],
    ),
  );
  return (
    <ol className="grid gap-4 text-sm">
      {prompt && (
        <Turn
          initial="⌘"
          author="Kelly's code"
          avatarClass="bg-zinc-200 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300"
        >
          <Fold summary="The prompt: the signals, the book and the theses">
            <pre className="whitespace-pre-wrap text-xs leading-relaxed">
              {prompt}
            </pre>
          </Fold>
        </Turn>
      )}
      {transcript.map((m, i) => {
        if (m.role === "user") {
          return (
            <li key={i} className="text-center text-xs text-zinc-500">
              Reminder from the code: “{m.content}”
            </li>
          );
        }
        if (m.role === "tool") return null; // shown under its call
        const { thinking, text } = split(m.content);
        return (
          <Turn
            key={i}
            initial="K"
            author="Kelly"
            avatarClass=""
            avatar={<KellyAvatar />}
          >
            {thinking && (
              <Fold summary="Thinking">
                <p className="whitespace-pre-wrap text-zinc-600 italic dark:text-zinc-400">
                  {thinking}
                </p>
              </Fold>
            )}
            {text && <Bubble>{bold(text)}</Bubble>}
            {(m.tool_calls ?? []).map((call) => (
              <Call
                key={call.id}
                call={call}
                answer={answers.get(call.id)?.content}
              />
            ))}
          </Turn>
        );
      })}
    </ol>
  );
}

// A tool call and its answer. submit_targets is answered by the risk engine: its verdict
// is shown as the risk engine's reply, not folded away.
function Call({ call, answer }: { call: ToolCall; answer?: string }) {
  const name = call.function.name;
  const args = parse(call.function.arguments);
  if (name === "submit_targets") {
    const targets = readTargets(args);
    const rejected = answer?.startsWith("Invalid submission");
    return (
      <div className="grid gap-2">
        <Fold
          summary={
            targets
              ? `⚙ submit_targets · ${targets.length} targets`
              : "⚙ submit_targets · arguments as sent"
          }
        >
          {targets ? (
            <ul className="grid gap-0.5 text-xs tabular-nums">
              {targets.map((t, i) => (
                <li key={i}>
                  <span className="inline-block w-12 font-medium">
                    {t.symbol}
                  </span>
                  {t.direction === "flat"
                    ? "flat"
                    : typeof t.size === "number"
                      ? `${t.direction} ${(t.size * 100).toFixed(1)}%`
                      : `${t.direction} ${String(t.size)}`}
                </li>
              ))}
            </ul>
          ) : (
            <pre className="overflow-x-auto text-xs leading-relaxed">
              {call.function.arguments}
            </pre>
          )}
        </Fold>
        {answer && (
          <div className="flex gap-3">
            <Avatar
              initial="R"
              avatarClass="bg-zinc-300 text-zinc-700 dark:bg-zinc-700 dark:text-zinc-200"
            />
            <div className="min-w-0">
              <p className="mb-1 text-xs font-semibold text-zinc-900 dark:text-zinc-100">
                Risk engine
                {rejected && (
                  <span className="font-normal text-amber-600">
                    {" "}
                    · rejected
                  </span>
                )}
              </p>
              <Bubble warning={rejected}>
                <span className="whitespace-pre-wrap tabular-nums">
                  {answer}
                </span>
              </Bubble>
            </div>
          </div>
        )}
      </div>
    );
  }
  // Other tools read data: their call in one line, their answer folded.
  const shown =
    args && typeof args === "object"
      ? Object.values(args).join(", ")
      : call.function.arguments;
  return (
    <Fold summary={`⚙ ${name}(${shown})`}>
      <pre className="overflow-x-auto text-xs leading-relaxed">
        {answer ?? "no answer"}
      </pre>
    </Fold>
  );
}

function Turn({
  initial,
  author,
  avatarClass,
  avatar,
  children,
}: {
  initial: string;
  author: string;
  avatarClass: string;
  avatar?: React.ReactNode; // a drawn avatar, in place of the initial
  children: React.ReactNode;
}) {
  return (
    <li className="flex gap-3">
      {avatar ?? <Avatar initial={initial} avatarClass={avatarClass} />}
      <div className="grid min-w-0 max-w-3xl flex-1 gap-2">
        <p className="text-xs font-semibold text-zinc-900 dark:text-zinc-100">
          {author}
        </p>
        {children}
      </div>
    </li>
  );
}

function Avatar({
  initial,
  avatarClass,
}: {
  initial: string;
  avatarClass: string;
}) {
  return (
    <span
      aria-hidden
      className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-xs font-semibold ${avatarClass}`}
    >
      {initial}
    </span>
  );
}

function Bubble({
  warning = false,
  children,
}: {
  warning?: boolean;
  children: React.ReactNode;
}) {
  return (
    <div
      className={`rounded-2xl rounded-tl-sm px-4 py-3 whitespace-pre-wrap ${
        warning
          ? "border border-amber-500/40 bg-amber-50 dark:bg-amber-950/30"
          : "bg-zinc-100 dark:bg-zinc-800/70"
      }`}
    >
      {children}
    </div>
  );
}

function Fold({
  summary,
  children,
}: {
  summary: string;
  children: React.ReactNode;
}) {
  return (
    <details className="group rounded-lg border border-zinc-200 px-3 py-2 dark:border-zinc-800">
      <summary className="cursor-pointer list-none font-mono text-xs text-zinc-600 dark:text-zinc-400">
        <span className="mr-1 inline-block transition-transform group-open:rotate-90">
          ›
        </span>
        {summary}
      </summary>
      <div className="mt-2">{children}</div>
    </details>
  );
}

// Mistral sends a string, or chunks: the thinking apart from the text.
function split(content: string | Chunk[] | null): {
  thinking: string;
  text: string;
} {
  if (content === null) return { thinking: "", text: "" };
  if (typeof content === "string") return { thinking: "", text: content };
  const thinking = content
    .flatMap((c) =>
      c.type === "thinking" ? c.thinking.map((t) => t.text) : [],
    )
    .join("\n");
  const text = content
    .flatMap((c) => (c.type === "text" ? [c.text] : []))
    .join("\n");
  return { thinking, text };
}

// The agent writes Markdown: only its **bold** is rendered, the rest stays as written.
function bold(text: string): React.ReactNode[] {
  return text
    .split(/\*\*(.+?)\*\*/g)
    .map((part, i) => (i % 2 ? <strong key={i}>{part}</strong> : part));
}

type Target = { symbol: string; direction: string; size: unknown };

// The targets the agent submitted, or null when its arguments are not a list of them: a
// model can send a list as a string, a null item, or a map. Those are what the risk engine
// rejects, so the page shows them as sent rather than fail on them.
function readTargets(args: Record<string, unknown> | null): Target[] | null {
  const targets = args?.targets;
  if (!Array.isArray(targets)) return null;
  return targets.filter(
    (t): t is Target =>
      typeof t === "object" && t !== null && typeof t.symbol === "string",
  );
}

function parse(json: string): Record<string, unknown> | null {
  try {
    return JSON.parse(json);
  } catch {
    return null;
  }
}
