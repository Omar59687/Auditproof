import { NextResponse } from "next/server";
import type { HealthResponse } from "@/lib/api-types";

type HealthPayload = HealthResponse & {
  llm_reachable?: boolean;
  available_models?: string[];
};

const BACKEND_BASE =
  process.env.NEXT_PUBLIC_AUDITPROOF_API_URL?.replace(/\/+$/, "") ||
  "http://127.0.0.1:8000/api/v1";

export async function GET() {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 2000);
  try {
    const res = await fetch(`${BACKEND_BASE}/health`, {
      method: "GET",
      headers: { Accept: "application/json" },
      signal: controller.signal,
      cache: "no-store",
    });

    if (!res.ok) {
      return NextResponse.json({ reachable: false }, { status: 200 });
    }
    const health = (await res.json()) as HealthPayload;
    return NextResponse.json({ reachable: true, health }, { status: 200 });
  } catch {
    return NextResponse.json({ reachable: false }, { status: 200 });
  } finally {
    clearTimeout(timeout);
  }
}
