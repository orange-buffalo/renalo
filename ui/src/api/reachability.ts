export function backendUnavailable(status: number) {
  return status === 408 || status >= 500;
}

// Bound time waiting for response headers on short requests, without imposing
// a deadline on response bodies or replacing a caller's cancellation signal.
export async function fetchWithDeadline(
  input: RequestInfo,
  init: RequestInit = {},
) {
  const controller = new AbortController();
  const timer = setTimeout(
    () =>
      controller.abort(new DOMException("Renalo timed out", "TimeoutError")),
    12000,
  );
  try {
    return await fetch(input, {
      ...init,
      signal: init.signal
        ? AbortSignal.any([init.signal, controller.signal])
        : controller.signal,
    });
  } finally {
    clearTimeout(timer);
  }
}
