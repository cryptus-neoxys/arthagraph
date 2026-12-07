import type { VNode } from "./types.js";

type Child = VNode | string | number | null | undefined | false;

/** Tiny element helper for satori's React-like object tree. */
export function h(
  type: string,
  props: Record<string, unknown>,
  ...children: readonly Child[]
): VNode {
  const visible = children.filter(
    (child): child is VNode | string | number =>
      child !== null && child !== undefined && child !== false,
  );
  return {
    type,
    props: {
      ...props,
      children: visible.length === 1 ? visible[0] : visible,
    },
  };
}
