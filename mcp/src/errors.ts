/**
 * Stable error surface for every ArthaGraph MCP tool.
 *
 * Tool failures never leak stack traces, filesystem paths, environment values,
 * or upstream response bodies. Callers receive a machine-readable code, a short
 * message, and an optional details object.
 */

export type ToolErrorCode = "INVALID_INPUT" | "NOT_FOUND" | "DATA_UNAVAILABLE" | "INTERNAL";

export interface ToolErrorBody {
  code: ToolErrorCode;
  message: string;
  details?: Record<string, unknown>;
}

export class ArthagraphError extends Error {
  readonly code: ToolErrorCode;
  readonly details: Record<string, unknown> | undefined;

  constructor(code: ToolErrorCode, message: string, details?: Record<string, unknown>) {
    super(message);
    this.name = "ArthagraphError";
    this.code = code;
    this.details = details;
  }
}

export function invalidInput(message: string, details?: Record<string, unknown>): ArthagraphError {
  return new ArthagraphError("INVALID_INPUT", message, details);
}

export function notFound(message: string, details?: Record<string, unknown>): ArthagraphError {
  return new ArthagraphError("NOT_FOUND", message, details);
}

export function dataUnavailable(
  message: string,
  details?: Record<string, unknown>,
): ArthagraphError {
  return new ArthagraphError("DATA_UNAVAILABLE", message, details);
}

export function toErrorBody(error: unknown): ToolErrorBody {
  if (error instanceof ArthagraphError) {
    return {
      code: error.code,
      message: error.message,
      ...(error.details ? { details: error.details } : {}),
    };
  }
  return {
    code: "INTERNAL",
    message: "The ArthaGraph MCP server could not complete the request.",
  };
}
