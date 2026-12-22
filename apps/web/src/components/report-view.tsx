"use client";

import { useState } from "react";

import type {
  DeckChart,
  DeckSlide,
  DeckTable,
  NarrativeEdit,
  NarrativeOrigin,
  ReportPayload,
  ReportSection,
} from "@/lib/types";

import { ChecksList, IssuesList } from "./checks-list";
import { Badge, Button, ErrorText, Muted } from "./ui";

const ORIGIN_TEXT: Record<NarrativeOrigin, string> = {
  model: "written by the model, figures inserted by code",
  code: "written by code",
  edited: "edited in review",
};

const SECTIONS: { id: ReportSection; label: string }[] = [
  { id: "headline", label: "Headline" },
  { id: "summary", label: "Summary points" },
  { id: "funding", label: "Funding points" },
  { id: "risks", label: "Risk points" },
];

export function ReportView({
  payload,
  downloadUrl,
  onEdit,
}: {
  payload: ReportPayload;
  downloadUrl: string;
  onEdit?: (edit: NarrativeEdit) => Promise<void>;
}) {
  const { deck, narrative } = payload;
  return (
    <div className="flex flex-col gap-8">
      <div className="flex flex-wrap items-center gap-3">
        <a
          href={downloadUrl}
          download
          className="rounded-md bg-zinc-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-zinc-700"
        >
          Download PowerPoint
        </a>
        <Muted>
          {deck.slides.length} slides, built from the approved plan on {deck.prepared_on}.
          {narrative.edited_by ? ` Words edited by ${narrative.edited_by}.` : ""}
        </Muted>
      </div>

      <ol aria-label="Slides" className="flex flex-col gap-6">
        {deck.slides.map((slide, i) => (
          <li key={i}>
            <SlidePreview slide={slide} number={i + 1} total={deck.slides.length} />
          </li>
        ))}
      </ol>

      {onEdit ? (
        <NarrativeEditor payload={payload} onEdit={onEdit} />
      ) : (
        <Origins origins={narrative.origins} />
      )}

      <div className="flex flex-col gap-3">
        <ChecksList checks={payload.checks} />
        <IssuesList
          issues={[
            ...payload.notes,
            ...payload.rejected_commentary.map((e) => `Narrative point dropped: ${e}`),
          ].map((message) => ({ severity: "warning" as const, message, period: null, line: null }))}
        />
      </div>
    </div>
  );
}

function Origins({ origins }: { origins: Record<ReportSection, NarrativeOrigin> }) {
  return (
    <ul className="flex flex-wrap gap-2 text-xs">
      {SECTIONS.map((s) => (
        <li key={s.id}>
          <Badge tone={origins[s.id] === "edited" ? "info" : "neutral"}>
            {s.label}: {ORIGIN_TEXT[origins[s.id]]}
          </Badge>
        </li>
      ))}
    </ul>
  );
}

function SlidePreview({ slide, number, total }: { slide: DeckSlide; number: number; total: number }) {
  const chartBeside = slide.chart !== null && slide.layout !== "side_by_side" && slide.bullets.length > 0;
  const points = slide.bullets.length > 0 && (
    <section aria-label={slide.bullets_title || "Points"}>
      {slide.bullets_title && <h4 className="mb-1 text-sm font-semibold">{slide.bullets_title}</h4>}
      <ul className="flex list-disc flex-col gap-1 pl-5 text-sm">
        {slide.bullets.map((b, i) => (
          <li key={i}>{b}</li>
        ))}
      </ul>
    </section>
  );
  return (
    <article
      aria-label={`Slide ${number}: ${slide.title}`}
      className="flex flex-col gap-4 rounded-lg border border-zinc-200 p-5"
    >
      <header className="flex items-baseline justify-between gap-4">
        <div>
          <h3 className="text-lg font-semibold">{slide.title}</h3>
          <p className="text-sm text-teal-700">{slide.takeaway}</p>
        </div>
        <span className="text-xs text-zinc-500">
          {number} / {total}
        </span>
      </header>
      {slide.tiles.length > 0 && (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {slide.tiles.map((tile) => (
            <div key={tile.label} className="rounded-md bg-zinc-50 p-3">
              <p className="text-xs text-zinc-500">{tile.label}</p>
              <p
                className={`text-xl font-semibold tabular-nums ${
                  tile.tone === "good"
                    ? "text-emerald-700"
                    : tile.tone === "bad"
                      ? "text-red-700"
                      : ""
                }`}
              >
                {tile.value}
              </p>
              <p className="text-xs text-zinc-500">{tile.note}</p>
            </div>
          ))}
        </div>
      )}
      {slide.layout === "side_by_side" && slide.table && slide.chart ? (
        <div className="grid gap-4 md:grid-cols-2">
          <SlideTable table={slide.table} />
          <MiniChart chart={slide.chart} />
        </div>
      ) : (
        <>
          {slide.table && <SlideTable table={slide.table} />}
          {slide.chart && slide.bullets.length === 0 && <MiniChart chart={slide.chart} />}
        </>
      )}
      {slide.chart && chartBeside ? (
        <div className="grid gap-4 md:grid-cols-[3fr_2fr]">
          <MiniChart chart={slide.chart} />
          {points}
        </div>
      ) : (
        points
      )}
      {slide.footnote && <p className="text-xs text-zinc-500">{slide.footnote}</p>}
    </article>
  );
}

function SlideTable({ table }: { table: DeckTable }) {
  const numeric = table.right_aligned ?? table.column_weights === null;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs tabular-nums">
        <thead>
          <tr className="bg-slate-800 text-white">
            {table.columns.map((c, i) => (
              <th key={i} className={`px-2 py-1 font-medium ${i && numeric ? "text-right" : "text-left"}`}>
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.rows.map((row) => (
            <tr key={row.label} className="border-b border-zinc-100">
              <th scope="row" className={`px-2 py-1 text-left ${row.bold ? "font-semibold" : "font-normal"}`}>
                {row.label}
              </th>
              {row.cells.map((cell, i) => {
                const shaded = table.first_forecast_column !== null && i + 1 >= table.first_forecast_column;
                return (
                  <td
                    key={i}
                    className={`px-2 py-1 ${numeric ? "text-right" : ""} ${row.bold ? "font-semibold" : ""} ${
                      shaded ? "bg-sky-50" : ""
                    }`}
                  >
                    {cell}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      {table.unit_note && <p className="mt-1 text-xs text-zinc-500">{table.unit_note}</p>}
    </div>
  );
}

const SERIES_COLOURS = ["#1e3a5f", "#0f766e", "#b91c1c"];

/** A small SVG version of the slide's chart; the PowerPoint has the native, editable one. */
export function MiniChart({ chart }: { chart: DeckChart }) {
  const width = 480;
  const height = 200;
  const pad = { top: 10, right: 10, bottom: 24, left: 44 };
  const values = chart.series.flatMap((s) => s.values).filter((v): v is number => v !== null);
  const ticks = axisTicks(Math.min(0, ...values), Math.max(0, ...values));
  const min = ticks[0];
  const max = ticks[ticks.length - 1];
  const span = max - min || 1;
  const y = (v: number) => pad.top + ((max - v) / span) * (height - pad.top - pad.bottom);
  const n = chart.categories.length;
  const band = (width - pad.left - pad.right) / Math.max(n, 1);
  const x = (i: number) => pad.left + band * (i + 0.5);
  return (
    <figure className="flex flex-col gap-1">
      <figcaption className="text-sm font-semibold">{chart.title}</figcaption>
      <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={chart.title} className="max-h-56 w-full">
        {ticks.map((t) => (
          <g key={t}>
            <line x1={pad.left} x2={width - pad.right} y1={y(t)} y2={y(t)} stroke="#e5e7eb" />
            <text x={pad.left - 6} y={y(t) + 4} textAnchor="end" fontSize={11} fill="#6b7280">
              {formatTick(t)}
            </text>
          </g>
        ))}
        <line x1={pad.left} x2={width - pad.right} y1={y(0)} y2={y(0)} stroke="#9ca3af" />
        {chart.kind === "columns"
          ? chart.series.map((s, si) => {
              const barWidth = (band * 0.7) / chart.series.length;
              return s.values.map((v, i) =>
                v === null ? null : (
                  <rect
                    key={`${si}-${i}`}
                    x={x(i) - band * 0.35 + si * barWidth}
                    y={Math.min(y(v), y(0))}
                    width={barWidth}
                    height={Math.abs(y(v) - y(0))}
                    fill={SERIES_COLOURS[si % SERIES_COLOURS.length]}
                  >
                    <title>{`${s.name} ${chart.categories[i]}: ${formatTick(v)}`}</title>
                  </rect>
                ),
              );
            })
          : chart.series.map((s, si) => (
              <g key={si} fill={SERIES_COLOURS[si % SERIES_COLOURS.length]}>
                <polyline
                  fill="none"
                  strokeWidth={2}
                  stroke={SERIES_COLOURS[si % SERIES_COLOURS.length]}
                  points={s.values
                    .map((v, i) => (v === null ? null : `${x(i)},${y(v)}`))
                    .filter(Boolean)
                    .join(" ")}
                />
                {s.values.map((v, i) =>
                  v === null ? null : (
                    <circle key={i} cx={x(i)} cy={y(v)} r={3}>
                      <title>{`${s.name} ${chart.categories[i]}: ${formatTick(v)}`}</title>
                    </circle>
                  ),
                )}
              </g>
            ))}
        {chart.categories.map((c, i) => (
          <text key={c} x={x(i)} y={height - 6} textAnchor="middle" fontSize={11} fill="#6b7280">
            {c}
          </text>
        ))}
      </svg>
      <p className="flex flex-wrap gap-3 text-xs text-zinc-500">
        {chart.series.map((s, si) => (
          <span key={s.name} className="flex items-center gap-1">
            <span
              className="inline-block h-2 w-3"
              style={{ background: SERIES_COLOURS[si % SERIES_COLOURS.length] }}
            />
            {s.name}
          </span>
        ))}
        {chart.unit_note && <span>{chart.unit_note}</span>}
      </p>
    </figure>
  );
}

/** Round axis steps (1, 2 or 5 times a power of ten) covering the data, zero included. */
export function axisTicks(low: number, high: number, target = 5): number[] {
  if (low === high) return [low, low + 1];
  const raw = (high - low) / target;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = ([1, 2, 5, 10].find((m) => m * power >= raw) ?? 10) * power;
  const ticks: number[] = [];
  let t = Math.floor(low / step) * step;
  for (;;) {
    ticks.push(Math.round(t / step) * step);
    if (t >= high - step * 1e-9) break;
    t += step;
  }
  return ticks;
}

const formatTick = (v: number) =>
  v.toLocaleString("en-GB", { maximumFractionDigits: Math.abs(v) < 10 ? 1 : 0 });

const lines = (text: string) =>
  text
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean);

function NarrativeEditor({
  payload,
  onEdit,
}: {
  payload: ReportPayload;
  onEdit: (edit: NarrativeEdit) => Promise<void>;
}) {
  const { narrative } = payload;
  const initial = {
    headline: narrative.headline,
    summary: narrative.summary.join("\n"),
    funding: narrative.funding.join("\n"),
    risks: narrative.risks.join("\n"),
  };
  const [draft, setDraft] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const changes: NarrativeEdit = {};
  if (draft.headline.trim() !== narrative.headline) changes.headline = draft.headline.trim();
  for (const id of ["summary", "funding", "risks"] as const) {
    const points = lines(draft[id]);
    if (points.join("\n") !== narrative[id].join("\n")) changes[id] = points;
  }
  const changed = Object.keys(changes).length > 0;
  const empty = (["summary", "funding", "risks"] as const).some(
    (id) => id in changes && (changes[id]?.length ?? 0) === 0,
  );

  return (
    <section aria-label="Edit the report's words" className="flex flex-col gap-3">
      <h3 className="font-semibold">Words on the slides</h3>
      <Muted>
        Rewrite the headline or the points (one per line). Figures in the tables, tiles and charts
        come from the approved plan; change them through the earlier stages.
      </Muted>
      {SECTIONS.map((s) => (
        <label key={s.id} className="flex flex-col gap-1 text-sm">
          <span className="flex items-center gap-2 font-medium">
            {s.label}
            <Badge tone={narrative.origins[s.id] === "edited" ? "info" : "neutral"}>
              {ORIGIN_TEXT[narrative.origins[s.id]]}
            </Badge>
          </span>
          {s.id === "headline" ? (
            <input
              value={draft.headline}
              maxLength={300}
              onChange={(e) => setDraft({ ...draft, headline: e.target.value })}
              className="rounded-md border border-zinc-300 px-2 py-1"
            />
          ) : (
            <textarea
              rows={3}
              value={draft[s.id]}
              onChange={(e) => setDraft({ ...draft, [s.id]: e.target.value })}
              className="rounded-md border border-zinc-300 px-2 py-1"
            />
          )}
        </label>
      ))}
      <ErrorText error={error ?? (empty ? "Each section needs at least one point." : null)} />
      <div className="flex gap-2">
        <Button
          disabled={!changed || empty || busy}
          onClick={async () => {
            setBusy(true);
            setError(null);
            try {
              await onEdit(changes);
            } catch (e) {
              setError(e instanceof Error ? e.message : "Could not save");
            } finally {
              setBusy(false);
            }
          }}
        >
          Save words
        </Button>
        <Button variant="secondary" disabled={!changed || busy} onClick={() => setDraft(initial)}>
          Undo changes
        </Button>
      </div>
    </section>
  );
}
