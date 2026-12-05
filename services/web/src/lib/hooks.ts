import { useCallback, useEffect, useRef, useState } from "react";
import { addShopNames } from "./text";
import { api, ApiError, CONTROL, type RealShop, type AgentTrail, type Approval, type AuditCheck, type ControlEvent, type MandateView, type Payment, type QuarantineItem, type Wallet } from "./api";
import { forgetKey, loadOrCreateKey, publicJwk, signJws, thumbprint } from "./crypto";
import type { PermissionRequest } from "./demo";

export const USER_ID = "demo-user";

export type Signer = {
  kid: string;
  sign: (claims: object, typ: string) => Promise<string>;
};

type KeyState =
  | { state: "loading" }
  | { state: "ready"; signer: Signer }
  | { state: "conflict"; message: string }
  | { state: "error"; message: string };

/** The user's browser-held key, registered with control (first key wins; see DECISIONS). */
export function useUserKey() {
  const [key, setKey] = useState<KeyState>({ state: "loading" });

  const setup = useCallback(async () => {
    try {
      const pair = await loadOrCreateKey();
      const jwk = await publicJwk(pair);
      const kid = await thumbprint(jwk);
      await api.post(`/users/${USER_ID}/keys`, { jwk });
      setKey({ state: "ready", signer: { kid, sign: (claims, typ) => signJws(claims, typ, pair, kid) } });
    } catch (e) {
      if (e instanceof ApiError && e.code === "endorsement_required") {
        setKey({ state: "conflict", message: "ამ მომხმარებელს უკვე აქვს სხვა გასაღები (სხვა ბრაუზერში)." });
      } else {
        setKey({ state: "error", message: e instanceof Error ? e.message : String(e) });
      }
    }
  }, []);

  useEffect(() => {
    void setup();
  }, [setup]);

  const resetForDemo = useCallback(async () => {
    await api.post("/demo/reset-keys");
    await forgetKey();
    setKey({ state: "loading" });
    await setup();
  }, [setup]);

  return { key, resetForDemo };
}

/** Live event stream from control (Server-Sent Events) with automatic reconnect. */
export function useEvents(onEvent: (e: ControlEvent) => void) {
  const [connected, setConnected] = useState(false);
  const handler = useRef(onEvent);
  handler.current = onEvent;
  useEffect(() => {
    const es = new EventSource(`${CONTROL}/events`);
    es.onopen = () => setConnected(true);
    es.onerror = () => setConnected(false);
    es.onmessage = (m) => {
      try {
        handler.current(JSON.parse(m.data) as ControlEvent);
      } catch {
        /* ignore malformed */
      }
    };
    return () => es.close();
  }, []);
  return connected;
}

/** Everything the dashboard shows, refreshed when an event says it changed. */
export function useControlState() {
  const [events, setEvents] = useState<ControlEvent[]>([]);
  const [mandates, setMandates] = useState<MandateView[]>([]);
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [quarantine, setQuarantine] = useState<QuarantineItem[]>([]);
  const [audit, setAudit] = useState<AuditCheck | null>(null);
  const [wallet, setWallet] = useState<Wallet | null>(null);
  const [payments, setPayments] = useState<Payment[]>([]);
  const [requests, setRequests] = useState<PermissionRequest[]>([]);
  const [activity, setActivity] = useState<AgentTrail[]>([]);

  const refresh = useCallback(async () => {
    const [m, a, q, v, w, p, r, t] = await Promise.all([
      api.get<MandateView[]>("/mandates"),
      api.get<Approval[]>("/approvals"),
      api.get<QuarantineItem[]>("/quarantine"),
      api.get<AuditCheck>("/audit/verify"),
      api.get<Wallet>("/wallet"),
      api.get<Payment[]>("/payments"),
      api.get<PermissionRequest[]>("/permission-requests"),
      api.get<AgentTrail[]>("/activity"),
    ]);
    setMandates(m);
    setApprovals(a);
    setQuarantine(q);
    setAudit(v);
    setWallet(w);
    setPayments(p);
    setRequests(r);
    setActivity(t);
  }, []);

  useEffect(() => {
    refresh().catch(() => undefined);
  }, [refresh]);

  // the real shops' names (services/realshops keeps the list); a re-render once they are in
  const [, setShopNames] = useState(0);
  useEffect(() => {
    api.get<{ real_shops: Record<string, RealShop> }>("/config")
      .then((c) => { addShopNames(c.real_shops ?? {}); setShopNames((n) => n + 1); })
      .catch(() => undefined);
  }, []);

  const pending = useRef<number | null>(null);
  const connected = useEvents((e) => {
    if (e.type === "audit_head") {
      setAudit((prev) => (prev ? { ...prev, head: e.data.head } : prev));
      return;
    }
    setEvents((prev) => (prev.some((p) => p.id === e.id) ? prev : [e, ...prev].slice(0, 1500)));
    if (pending.current === null) {
      pending.current = window.setTimeout(() => {
        pending.current = null;
        refresh().catch(() => undefined);
      }, 150);
    }
  });

  return { events, mandates, approvals, quarantine, audit, wallet, payments, requests, activity, refresh, connected, setAudit };
}

export function useNow(intervalMs = 1000) {
  const [now, setNow] = useState(() => Math.floor(Date.now() / 1000));
  useEffect(() => {
    const t = window.setInterval(() => setNow(Math.floor(Date.now() / 1000)), intervalMs);
    return () => window.clearInterval(t);
  }, [intervalMs]);
  return now;
}

export type ControlState = ReturnType<typeof useControlState>;

// ---- a tiny hash router: "#/approval/apr-1" -> { name: "approval", id: "apr-1" }

export type Route = { name: string; id?: string };

function parse(hash: string): Route {
  const [name, ...rest] = hash.replace(/^#\/?/, "").split("/");
  return { name: name || "home", id: rest.length ? decodeURIComponent(rest.join("/")) : undefined };
}

export function useRoute() {
  const [route, setRoute] = useState<Route>(() => parse(window.location.hash));
  useEffect(() => {
    const on = () => {
      setRoute(parse(window.location.hash));
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return route;
}

export function go(name: string, id?: string) {
  window.location.hash = id ? `/${name}/${encodeURIComponent(id)}` : `/${name}`;
}
