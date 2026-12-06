/**
 * Creates a standardized AbortError across DOM and non-DOM test environments.
 */
export function createAbortError(message: string): Error {
  return typeof DOMException !== "undefined"
    ? new DOMException(message, "AbortError")
    : Object.assign(new Error(message), { name: "AbortError" });
}
