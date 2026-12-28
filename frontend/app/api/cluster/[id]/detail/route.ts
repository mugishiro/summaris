import { NextRequest, NextResponse } from 'next/server';

import { fetchClusterByIdFresh } from '../../../../../lib/api-client';
import { requestMockSummary } from '../../../../../lib/mock-data';

const API_BASE_URL =
  process.env.NEWS_API_BASE_URL ?? process.env.NEXT_PUBLIC_API_BASE_URL ?? '';

async function callContentApi(path: string, init: RequestInit) {
  if (!API_BASE_URL) {
    return NextResponse.json({ message: 'Content API is not configured.' }, { status: 500 });
  }

  const base = API_BASE_URL.replace(/\/+$/, '');
  const response = await fetch(`${base}${path}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      Accept: 'application/json',
      ...(init.headers ?? {}),
    },
  });

  const text = await response.text();
  let body: unknown = {};
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = { message: text };
    }
  }

  return NextResponse.json(body, { status: response.status });
}

export async function POST(_request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (process.env.NODE_ENV === 'development') {
    const cluster = requestMockSummary(id);
    if (!cluster) return NextResponse.json({ message: 'Cluster not found' }, { status: 404 });
    return NextResponse.json({ cluster }, { status: cluster.detailStatus === 'pending' ? 202 : 200 });
  }
  const path = `/clusters/${encodeURIComponent(id)}/summaries`;
  return callContentApi(path, { method: 'POST' });
}

export async function GET(_request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const cluster = await fetchClusterByIdFresh(id);
  if (!cluster) {
    return NextResponse.json({ message: 'Cluster not found' }, { status: 404 });
  }
  return NextResponse.json(cluster, { status: 200 });
}
