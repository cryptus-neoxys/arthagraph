import { Resvg } from "@resvg/resvg-js";
import satori from "satori";
import { buildChart } from "./charts.js";
import { formatMonthShort } from "./format.js";
import { type LoadedFonts, loadFonts, THEME } from "./theme.js";
import type { CardModel, Tone, VNode } from "./types.js";
import { h } from "./vnode.js";

const MONO = "JetBrains Mono";
const SANS = "Inter";

function toneColor(tone: Tone): string {
  switch (tone) {
    case "positive":
      return THEME.emerald;
    case "negative":
      return THEME.rose;
    case "warning":
      return THEME.amber;
    case "accent":
      return THEME.sky;
    default:
      return THEME.ink;
  }
}

function toneTint(tone: Tone): string {
  switch (tone) {
    case "positive":
      return THEME.emeraldTint;
    case "negative":
      return THEME.roseTint;
    case "warning":
      return THEME.amberTint;
    case "accent":
      return THEME.skyTint;
    default:
      return THEME.surface;
  }
}

function brandMark(): VNode {
  return h(
    "svg",
    {
      width: 18,
      height: 18,
      viewBox: "0 0 18 18",
      style: { display: "flex" },
    },
    h("rect", { x: 1, y: 11, width: 3, height: 6, rx: 1, fill: THEME.inkMuted }),
    h("rect", { x: 7, y: 7, width: 3, height: 10, rx: 1, fill: THEME.ink }),
    h("rect", { x: 13, y: 2, width: 3, height: 15, rx: 1, fill: THEME.emerald }),
  );
}

function header(model: CardModel): VNode {
  const month = formatMonthShort(model.asOf);
  const year = model.asOf.slice(0, 4);
  return h(
    "div",
    {
      style: {
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        height: "30px",
      },
    },
    h(
      "div",
      {
        style: {
          display: "flex",
          alignItems: "center",
          gap: "10px",
        },
      },
      brandMark(),
      h(
        "div",
        {
          style: {
            fontFamily: SANS,
            fontSize: "15px",
            fontWeight: 700,
            letterSpacing: "0.18em",
            color: THEME.ink,
          },
        },
        "ARTHAGRAPH",
      ),
    ),
    h(
      "div",
      {
        style: {
          display: "flex",
          alignItems: "center",
          gap: "14px",
          fontFamily: MONO,
          fontSize: "11px",
          letterSpacing: "0.12em",
          color: THEME.inkMuted,
          textTransform: "uppercase",
        },
      },
      h("div", { style: { display: "flex" } }, model.typeLabel),
      h("div", {
        style: {
          width: "1px",
          height: "12px",
          backgroundColor: THEME.hairline,
        },
      }),
      h("div", { style: { display: "flex", color: THEME.ink } }, `${month} ${year}`),
    ),
  );
}

function idPill(model: CardModel): VNode {
  return h(
    "div",
    {
      style: {
        display: "flex",
        alignItems: "center",
        gap: "9px",
        height: "32px",
        padding: "0 14px",
        border: `1px solid ${THEME.hairline}`,
        borderRadius: "999px",
        backgroundColor: THEME.surface,
        alignSelf: "flex-start",
      },
    },
    h(
      "div",
      {
        style: {
          fontFamily: MONO,
          fontSize: "10px",
          fontWeight: 500,
          letterSpacing: "0.14em",
          color: THEME.sky,
          textTransform: "uppercase",
        },
      },
      model.canonicalLabel,
    ),
    h("div", {
      style: {
        width: "1px",
        height: "11px",
        backgroundColor: THEME.hairline,
      },
    }),
    h(
      "div",
      {
        style: {
          fontFamily: MONO,
          fontSize: "13px",
          fontWeight: 500,
          color: THEME.ink,
          letterSpacing: "0.01em",
        },
      },
      model.canonicalId,
    ),
  );
}

function deltaPill(model: CardModel): VNode | null {
  if (model.delta === null) return null;
  const color = toneColor(model.delta.tone);
  return h(
    "div",
    {
      style: {
        display: "flex",
        alignItems: "center",
        height: "29px",
        padding: "0 12px",
        borderRadius: "999px",
        border: `1px solid ${color}`,
        backgroundColor: toneTint(model.delta.tone),
        fontFamily: MONO,
        fontSize: "11.5px",
        fontWeight: 500,
        letterSpacing: "0.03em",
        color,
        alignSelf: "flex-start",
        whiteSpace: "nowrap",
      },
    },
    model.delta.text,
  );
}

function stats(model: CardModel): VNode {
  return h(
    "div",
    {
      style: {
        display: "flex",
        width: "100%",
        marginTop: "18px",
      },
    },
    ...model.stats.map((item, index) =>
      h(
        "div",
        {
          style: {
            display: "flex",
            flexDirection: "column",
            flex: 1,
            minWidth: 0,
            paddingLeft: index === 0 ? "0" : "14px",
            borderLeft: index === 0 ? "none" : `1px solid ${THEME.hairline}`,
          },
        },
        h(
          "div",
          {
            style: {
              fontFamily: MONO,
              fontSize: "9.5px",
              letterSpacing: "0.11em",
              color: THEME.inkMuted,
              textTransform: "uppercase",
              whiteSpace: "nowrap",
              overflow: "hidden",
              textOverflow: "ellipsis",
            },
          },
          item.label,
        ),
        h(
          "div",
          {
            style: {
              fontFamily: MONO,
              fontSize: item.value.length > 13 ? "16px" : "19px",
              fontWeight: 500,
              color: toneColor(item.tone ?? "neutral"),
              marginTop: "4px",
              whiteSpace: "nowrap",
              letterSpacing: "-0.01em",
            },
          },
          item.value,
        ),
      ),
    ),
  );
}

function hero(model: CardModel): VNode {
  const color = toneColor(model.heroTone);
  const pill = deltaPill(model);
  return h(
    "div",
    {
      style: {
        display: "flex",
        flexDirection: "column",
        width: "100%",
      },
    },
    h(
      "div",
      {
        style: {
          fontFamily: MONO,
          fontSize: "10.5px",
          fontWeight: 500,
          letterSpacing: "0.14em",
          color: THEME.inkMuted,
          textTransform: "uppercase",
        },
      },
      model.heroLabel,
    ),
    h(
      "div",
      {
        style: {
          display: "flex",
          alignItems: "flex-end",
          marginTop: "3px",
        },
      },
      h(
        "div",
        {
          style: {
            fontFamily: SANS,
            fontSize: "84px",
            fontWeight: 800,
            lineHeight: 0.95,
            letterSpacing: "-0.035em",
            color,
            whiteSpace: "nowrap",
          },
        },
        model.heroNumber,
      ),
      h(
        "div",
        {
          style: {
            fontFamily: MONO,
            fontSize: "23px",
            fontWeight: 500,
            color: THEME.inkMuted,
            marginLeft: "10px",
            marginBottom: "10px",
            letterSpacing: "0.02em",
          },
        },
        model.heroUnit,
      ),
    ),
    pill === null
      ? h("div", { style: { display: "flex", height: "12px" } })
      : h("div", { style: { display: "flex", marginTop: "12px" } }, pill),
    stats(model),
    model.warning === null
      ? null
      : h(
          "div",
          {
            style: {
              display: "flex",
              alignItems: "center",
              gap: "7px",
              marginTop: "11px",
              fontFamily: MONO,
              fontSize: "10.5px",
              letterSpacing: "0.03em",
              color: THEME.amber,
              whiteSpace: "nowrap",
              overflow: "hidden",
              textOverflow: "ellipsis",
            },
          },
          h("div", {
            style: {
              width: "5px",
              height: "5px",
              borderRadius: "1px",
              backgroundColor: THEME.amber,
              flexShrink: 0,
            },
          }),
          model.warning,
        ),
  );
}

function body(model: CardModel): VNode {
  const titleSize = model.title.length > 26 ? "50px" : "60px";
  return h(
    "div",
    {
      style: {
        display: "flex",
        flex: 1,
        minHeight: 0,
        marginTop: "24px",
        gap: "32px",
      },
    },
    h(
      "div",
      {
        style: {
          display: "flex",
          flexDirection: "column",
          width: "576px",
          flexShrink: 0,
        },
      },
      idPill(model),
      h(
        "div",
        {
          style: {
            fontFamily: SANS,
            fontSize: titleSize,
            fontWeight: 700,
            lineHeight: 1.02,
            letterSpacing: "-0.03em",
            color: THEME.ink,
            marginTop: "17px",
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
          },
        },
        model.title,
      ),
      h(
        "div",
        {
          style: {
            fontFamily: SANS,
            fontSize: "21px",
            fontWeight: 400,
            lineHeight: 1.35,
            color: THEME.inkMuted,
            marginTop: "9px",
            overflow: "hidden",
            lineClamp: 2,
          },
        },
        model.subtitle,
      ),
      h("div", { style: { display: "flex", flex: 1 } }),
      hero(model),
    ),
    h(
      "div",
      {
        style: {
          display: "flex",
          flexDirection: "column",
          width: "464px",
          flexShrink: 0,
          justifyContent: "flex-end",
        },
      },
      buildChart(model.chart),
    ),
  );
}

function footer(model: CardModel): VNode {
  return h(
    "div",
    {
      style: {
        display: "flex",
        alignItems: "flex-end",
        justifyContent: "space-between",
        gap: "24px",
        marginTop: "16px",
        paddingTop: "13px",
        borderTop: `1px solid ${THEME.hairline}`,
      },
    },
    h(
      "div",
      {
        style: {
          display: "flex",
          flexDirection: "column",
          gap: "4px",
          minWidth: 0,
        },
      },
      h(
        "div",
        {
          style: {
            display: "flex",
            alignItems: "center",
            gap: "8px",
            fontFamily: MONO,
            fontSize: "10.5px",
            letterSpacing: "0.04em",
            color: THEME.inkMuted,
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
          },
        },
        h(
          "span",
          {
            style: {
              color: THEME.inkDim,
              letterSpacing: "0.12em",
              textTransform: "uppercase",
            },
          },
          "SOURCE",
        ),
        h(
          "span",
          {
            style: {
              display: "flex",
              overflow: "hidden",
              textOverflow: "ellipsis",
            },
          },
          `${model.source} · as of ${model.asOf}`,
        ),
      ),
      h(
        "div",
        {
          style: {
            display: "flex",
            alignItems: "center",
            gap: "8px",
            fontFamily: MONO,
            fontSize: "10.5px",
            letterSpacing: "0.02em",
            color: THEME.inkDim,
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
          },
        },
        h(
          "span",
          {
            style: {
              letterSpacing: "0.12em",
              textTransform: "uppercase",
            },
          },
          "LICENSE",
        ),
        h("span", { style: { display: "flex", color: THEME.inkMuted } }, model.license),
      ),
    ),
    h(
      "div",
      {
        style: {
          display: "flex",
          alignItems: "center",
          gap: "7px",
          flexShrink: 0,
        },
      },
      h("div", {
        style: {
          width: "5px",
          height: "5px",
          borderRadius: "1px",
          backgroundColor: THEME.emerald,
        },
      }),
      h(
        "div",
        {
          style: {
            fontFamily: SANS,
            fontSize: "15px",
            fontWeight: 600,
            letterSpacing: "-0.01em",
            color: THEME.inkMuted,
          },
        },
        "arthagraph.org",
      ),
    ),
  );
}

/**
 * Build the 1200x630 satori element. Kept pure so layout can be inspected in a
 * test without rasterizing.
 */
export function cardElement(model: CardModel): VNode {
  return h(
    "div",
    {
      style: {
        position: "relative",
        width: "1200px",
        height: "630px",
        display: "flex",
        flexDirection: "column",
        boxSizing: "border-box",
        padding: "44px 64px 32px",
        backgroundColor: THEME.canvas,
        color: THEME.ink,
        fontFamily: SANS,
        overflow: "hidden",
      },
    },
    h("div", {
      style: {
        position: "absolute",
        left: "20px",
        top: "20px",
        right: "20px",
        bottom: "20px",
        border: `1px solid ${THEME.hairline}`,
      },
    }),
    header(model),
    h("div", {
      style: {
        width: "100%",
        height: "1px",
        backgroundColor: THEME.hairline,
        marginTop: "14px",
        flexShrink: 0,
      },
    }),
    body(model),
    footer(model),
  );
}

/**
 * Rasterize a card at exactly 1200x630. Fonts are embedded from local files and
 * resvg is told not to load system fonts, so output is machine-independent.
 */
export async function renderCardPng(
  model: CardModel,
  fonts: LoadedFonts = loadFonts(),
): Promise<Buffer> {
  const element = cardElement(model);
  const svg = await satori(element as never, {
    width: 1200,
    height: 630,
    fonts: [...fonts.fonts],
    embedFont: true,
  });

  const resvg = new Resvg(svg, {
    fitTo: { mode: "width", value: 1200 },
    background: THEME.canvas,
    font: { loadSystemFonts: false },
    shapeRendering: 2,
    textRendering: 2,
    imageRendering: 0,
    logLevel: "error",
  });
  const rendered = resvg.render();
  return Buffer.from(rendered.asPng());
}
