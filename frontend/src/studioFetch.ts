/** A browser reports a server that does not answer as "Failed to fetch" (Chrome, Edge),
 * "Load failed" (Safari) or "NetworkError…" (Firefox). Say what that means instead. */
export function unreachableText(method = "GET", online = true): string {
  const cause = "The MINA Studio server is not answering. It may be stopped or restarting.";
  const network = online ? "" : " This computer also reports no network connection.";
  return /^(GET|HEAD)$/i.test(method)
    ? `${cause}${network} Your open work stays in this window. Try again when the server is running.`
    : `${cause}${network} Your open work stays in this window. The action may already have been carried out: check that before you repeat it.`;
}

type Fetch = typeof fetch;

/** Explains requests to the Studio's own server; cancelled requests and other addresses are left as they are. */
export function explainedFetch(send: Fetch, origin: string, isOnline = () => navigator.onLine !== false): Fetch {
  return async (input, init) => {
    try { return await send(input, init); }
    catch (error) {
      const request = typeof Request !== "undefined" && input instanceof Request ? input : undefined;
      if (!(error instanceof TypeError) || (init?.signal ?? request?.signal)?.aborted) throw error;
      let address: URL;
      try { address = new URL(request?.url ?? String(input), origin); } catch { throw error; }
      if (address.origin !== origin) throw error;
      throw Object.assign(new TypeError(unreachableText(init?.method ?? request?.method, isOnline())), { cause: error });
    }
  };
}

if (typeof window !== "undefined" && typeof window.fetch === "function")
  window.fetch = explainedFetch(window.fetch.bind(window), window.location.origin);
