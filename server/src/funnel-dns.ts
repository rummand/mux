import dns from "node:dns";
import tls from "node:tls";

/**
 * A Tailscale Funnel name (`*.ts.net`) has several ingress addresses, and the system resolver hands back one of them.
 * When that ingress can't reach the node (seen 2026-12-29: two of three timed out the TLS handshake for hours, from
 * Railway and from the Mac alike), every fetch to the node fails though the node is up. So for a Funnel name, look up
 * all its addresses, finish a TLS handshake with each at once and connect to the first that answers; remember it for
 * a minute. Any other name, or a Funnel name where none answers, goes to the system resolver as before.
 */
const FUNNEL = /\.ts\.net$/i;
const KEEP_MS = 60_000;
const picked = new Map<string, { ip: string; at: number }>();

function firstAnswering(host: string, ips: string[]): Promise<string | null> {
  return new Promise((resolve) => {
    let left = ips.length, done = false;
    for (const ip of ips) {
      const s = tls.connect({ host: ip, port: 443, servername: host });
      const end = (ok: boolean) => {
        s.destroy();
        if (done) return;
        if (ok) { done = true; resolve(ip); } else if (--left === 0) { done = true; resolve(null); }
      };
      s.setTimeout(4000, () => end(false));
      s.once("secureConnect", () => end(true));
      s.once("error", () => end(false));
    }
  });
}

async function funnelAddress(host: string): Promise<string | null> {
  const hit = picked.get(host);
  if (hit && Date.now() - hit.at < KEEP_MS) return hit.ip;
  const ips = await dns.promises.resolve4(host).catch(() => [] as string[]);
  if (!ips.length) return null;
  const ip = ips.length === 1 ? ips[0] : await firstAnswering(host, ips);
  if (ip) picked.set(host, { ip, at: Date.now() });
  return ip;
}

export function useAnsweringFunnelIngress() {
  const system = dns.lookup;
  type Cb = (err: NodeJS.ErrnoException | null, address: string | dns.LookupAddress[], family?: number) => void;
  const lookup = (host: string, opts: unknown, cb?: unknown) => {
    const callback = (typeof opts === "function" ? opts : cb) as Cb;
    const o = (typeof opts === "function" ? {} : typeof opts === "number" ? { family: opts } : (opts ?? {})) as dns.LookupOptions;
    const fallback = () => (system as (h: string, o: dns.LookupOptions, cb: Cb) => void).call(dns, host, o, callback);
    if (!FUNNEL.test(host) || o.family === 6) return fallback();
    funnelAddress(host).then((ip) => {
      if (!ip) return fallback();
      if (o.all) callback(null, [{ address: ip, family: 4 }]);
      else callback(null, ip, 4);
    }, fallback);
  };
  (dns as { lookup: unknown }).lookup = lookup;
}
