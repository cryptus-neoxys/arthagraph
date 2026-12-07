import { THEME } from "./theme.js";
import type { ChartModel, ChartPoint, ChartSeries, VNode } from "./types.js";
import { h } from "./vnode.js";

const WIDTH = 464;
const HEIGHT = 160;
const TOP = 10;
const BOTTOM = 8;
const PLOT_HEIGHT = HEIGHT - TOP - BOTTOM;
const MONO = "JetBrains Mono";
const LABEL_SIZE = 11;

function dot(color: string): VNode {
  return h("div", {
    style: {
      width: "7px",
      height: "7px",
      borderRadius: "2px",
      backgroundColor: color,
      flexShrink: 0,
    },
  });
}

function legendItem(series: ChartSeries): VNode {
  return h(
    "div",
    {
      style: {
        display: "flex",
        alignItems: "center",
        gap: "6px",
      },
    },
    dot(series.color),
    h(
      "div",
      {
        style: {
          fontFamily: MONO,
          fontSize: `${LABEL_SIZE - 1}px`,
          letterSpacing: "0.08em",
          color: THEME.inkMuted,
          textTransform: "uppercase",
        },
      },
      series.label,
    ),
  );
}

function legend(chart: ChartModel): VNode {
  return h(
    "div",
    {
      style: {
        display: "flex",
        alignItems: "center",
        gap: "16px",
      },
    },
    ...chart.series.map((series) => legendItem(series)),
  );
}

interface Bounds {
  readonly maxPositive: number;
  readonly maxNegative: number;
  readonly zeroY: number;
  readonly positiveHeight: number;
  readonly negativeHeight: number;
}

function barBounds(chart: ChartModel): Bounds {
  let maxPositive = 0;
  let maxNegative = 0;
  for (const series of chart.series) {
    for (const point of series.values) {
      if (point.value > maxPositive) maxPositive = point.value;
      if (-point.value > maxNegative) maxNegative = -point.value;
    }
  }

  if (chart.baseline === "bottom") {
    const scale = Math.max(maxPositive, 1);
    return {
      maxPositive: scale,
      maxNegative: 0,
      zeroY: TOP + PLOT_HEIGHT,
      positiveHeight: PLOT_HEIGHT,
      negativeHeight: 0,
    };
  }

  if (maxPositive === 0 && maxNegative === 0) {
    return {
      maxPositive: 1,
      maxNegative: 1,
      zeroY: TOP + PLOT_HEIGHT / 2,
      positiveHeight: PLOT_HEIGHT / 2,
      negativeHeight: PLOT_HEIGHT / 2,
    };
  }
  if (maxPositive === 0) {
    return {
      maxPositive: 1,
      maxNegative,
      zeroY: TOP,
      positiveHeight: 0,
      negativeHeight: PLOT_HEIGHT,
    };
  }
  if (maxNegative === 0) {
    return {
      maxPositive,
      maxNegative: 1,
      zeroY: TOP + PLOT_HEIGHT,
      positiveHeight: PLOT_HEIGHT,
      negativeHeight: 0,
    };
  }

  const positiveHeight = (PLOT_HEIGHT * maxPositive) / (maxPositive + maxNegative);
  return {
    maxPositive,
    maxNegative,
    zeroY: TOP + positiveHeight,
    positiveHeight,
    negativeHeight: PLOT_HEIGHT - positiveHeight,
  };
}

function barChart(chart: ChartModel): VNode {
  const bounds = barBounds(chart);
  const series = chart.series.filter((entry) => entry.values.length > 0);
  const count = Math.max(...series.map((entry) => entry.values.length), 0);
  if (count === 0) return emptyChart(chart);

  const groupWidth = WIDTH / count;
  const gap = Math.max(2, Math.min(6, groupWidth * 0.08));
  const barWidth = Math.max(
    2,
    Math.min(22, (groupWidth - gap * (series.length + 1)) / Math.max(series.length, 1)),
  );
  const bars: VNode[] = [];

  for (let index = 0; index < count; index += 1) {
    const groupStart = index * groupWidth;
    const totalWidth = barWidth * series.length + gap * (series.length - 1);
    const startX = groupStart + (groupWidth - totalWidth) / 2;
    let cursor = startX;
    for (const entry of series) {
      const point = entry.values[index];
      if (point !== undefined) {
        const color =
          entry.signedColors === undefined
            ? entry.color
            : point.value >= 0
              ? entry.signedColors.positive
              : entry.signedColors.negative;
        const height =
          point.value >= 0
            ? (point.value / bounds.maxPositive) * bounds.positiveHeight
            : (-point.value / bounds.maxNegative) * bounds.negativeHeight;
        const y = point.value >= 0 ? bounds.zeroY - height : bounds.zeroY;
        bars.push(
          h("rect", {
            x: cursor.toFixed(2),
            y: y.toFixed(2),
            width: barWidth.toFixed(2),
            height: Math.max(1, height).toFixed(2),
            fill: color,
            rx: 2,
          }),
        );
      }
      cursor += barWidth + gap;
    }
  }

  const zeroLine = h("line", {
    x1: 0,
    y1: bounds.zeroY.toFixed(2),
    x2: WIDTH,
    y2: bounds.zeroY.toFixed(2),
    stroke: THEME.hairline,
    strokeWidth: 1,
  });

  return h(
    "svg",
    {
      width: WIDTH,
      height: HEIGHT,
      viewBox: `0 0 ${WIDTH} ${HEIGHT}`,
      style: { display: "flex" },
    },
    h("line", {
      x1: 0,
      y1: TOP,
      x2: WIDTH,
      y2: TOP,
      stroke: THEME.hairline,
      strokeWidth: 1,
      strokeOpacity: 0.45,
    }),
    zeroLine,
    ...bars,
  );
}

function linePoints(
  series: ChartSeries,
  count: number,
  min: number,
  max: number,
): Array<{ x: number; y: number; point: ChartPoint }> {
  const span = max - min === 0 ? 1 : max - min;
  const denominator = Math.max(count - 1, 1);
  return series.values.map((point, index) => ({
    x: (index / denominator) * WIDTH,
    y: TOP + ((max - point.value) / span) * PLOT_HEIGHT,
    point,
  }));
}

function lineChart(chart: ChartModel): VNode {
  const series = chart.series.filter((entry) => entry.values.length > 0);
  const count = Math.max(...series.map((entry) => entry.values.length), 0);
  if (count === 0) return emptyChart(chart);

  const allValues = series.flatMap((entry) => entry.values.map((point) => point.value));
  const min = Math.min(...allValues, 0);
  const max = Math.max(...allValues, 0);
  const span = max - min === 0 ? 1 : max - min;
  const zeroY = TOP + (max / span) * PLOT_HEIGHT;

  const elements: VNode[] = [
    h("line", {
      x1: 0,
      y1: zeroY.toFixed(2),
      x2: WIDTH,
      y2: zeroY.toFixed(2),
      stroke: THEME.hairline,
      strokeWidth: 1,
      strokeOpacity: 0.75,
    }),
  ];

  for (const entry of series) {
    const points = linePoints(entry, count, min, max);
    if (points.length === 0) continue;
    const path = points
      .map(
        (point, index) => `${index === 0 ? "M" : "L"}${point.x.toFixed(2)},${point.y.toFixed(2)}`,
      )
      .join(" ");
    if (series.length === 1) {
      const first = points.at(0);
      const last = points.at(-1);
      if (first !== undefined && last !== undefined) {
        const area = `${path} L${last.x.toFixed(2)},${zeroY.toFixed(2)} L${first.x.toFixed(
          2,
        )},${zeroY.toFixed(2)} Z`;
        elements.push(
          h("path", {
            d: area,
            fill: entry.color,
            fillOpacity: 0.08,
            stroke: "none",
          }),
        );
      }
    }
    elements.push(
      h("path", {
        d: path,
        fill: "none",
        stroke: entry.color,
        strokeWidth: 2.5,
        strokeLinecap: "round",
        strokeLinejoin: "round",
      }),
    );
    const lastPoint = points.at(-1);
    if (lastPoint !== undefined) {
      elements.push(
        h("circle", {
          cx: lastPoint.x.toFixed(2),
          cy: lastPoint.y.toFixed(2),
          r: 3.5,
          fill: entry.color,
        }),
      );
    }
  }

  return h(
    "svg",
    {
      width: WIDTH,
      height: HEIGHT,
      viewBox: `0 0 ${WIDTH} ${HEIGHT}`,
      style: { display: "flex" },
    },
    ...elements,
  );
}

function emptyChart(chart: ChartModel): VNode {
  return h(
    "div",
    {
      style: {
        width: `${WIDTH}px`,
        height: `${HEIGHT}px`,
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        borderBottom: `1px solid ${THEME.hairline}`,
        fontFamily: MONO,
        fontSize: "12px",
        color: THEME.inkMuted,
        textAlign: "center",
      },
    },
    chart.emptyLabel ?? "No comparable series",
  );
}

function shownLabelIndices(chart: ChartModel): number[] {
  const count = chart.monthLabels.length;
  if (count === 0) return [];
  if (chart.kind === "bars" && count <= 6) return chart.monthLabels.map((_, index) => index);
  if (count <= 3) return chart.monthLabels.map((_, index) => index);
  return [0, Math.floor((count - 1) / 2), count - 1];
}

function axisLabels(chart: ChartModel): VNode {
  const indices = shownLabelIndices(chart);
  return h(
    "div",
    {
      style: {
        display: "flex",
        justifyContent: "space-between",
        width: `${WIDTH}px`,
        marginTop: "7px",
      },
    },
    ...indices.map((index) =>
      h(
        "div",
        {
          style: {
            fontFamily: MONO,
            fontSize: "10px",
            letterSpacing: "0.06em",
            color: THEME.inkMuted,
            textTransform: "uppercase",
          },
        },
        chart.monthLabels[index] ?? "",
      ),
    ),
  );
}

/**
 * Render a crisp inline SVG chart. All geometry is authored here; no chart
 * library and no runtime JS is shipped with a card.
 */
export function buildChart(chart: ChartModel): VNode {
  const plot = chart.series.some((entry) => entry.values.length > 0)
    ? chart.kind === "bars"
      ? barChart(chart)
      : lineChart(chart)
    : emptyChart(chart);

  return h(
    "div",
    {
      style: {
        display: "flex",
        flexDirection: "column",
        width: `${WIDTH}px`,
      },
    },
    h(
      "div",
      {
        style: {
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          width: `${WIDTH}px`,
          height: "22px",
        },
      },
      h(
        "div",
        {
          style: {
            fontFamily: MONO,
            fontSize: "10px",
            letterSpacing: "0.12em",
            color: THEME.inkMuted,
            textTransform: "uppercase",
          },
        },
        chart.axisLabel,
      ),
      legend(chart),
    ),
    plot,
    axisLabels(chart),
    h(
      "div",
      {
        style: {
          display: "flex",
          justifyContent: "space-between",
          width: `${WIDTH}px`,
          marginTop: "5px",
          fontFamily: MONO,
          fontSize: "10px",
          letterSpacing: "0.04em",
          color: THEME.inkDim,
          textTransform: "uppercase",
        },
      },
      chart.periodLabel,
      h("div", { style: { display: "flex" } }, chart.kind === "bars" ? "SIGNED FLOW" : "SERIES"),
    ),
  );
}
