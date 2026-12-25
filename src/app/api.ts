import { Injectable } from '@angular/core';

import { API_URL } from './config';

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

const TOKEN_KEY = 'moodmap-album';

/**
 * Sends every request. A signed-in person is recognised by a cookie scripts can't read.
 * Someone without an account holds a key to their own anonymous album instead.
 */
@Injectable({ providedIn: 'root' })
export class Api {
  readonly enabled = API_URL !== '';
  private token = readToken();

  get hasAlbumKey(): boolean {
    return this.token !== '';
  }

  /** The API returns image addresses without the host. */
  src(path: string | null | undefined): string {
    return path?.startsWith('/') ? API_URL + path : (path ?? '');
  }

  async request<T>(method: string, path: string, body?: FormData | object): Promise<T> {
    return (await this.send(method, path, body)).json() as Promise<T>;
  }

  async bytes(path: string): Promise<ArrayBuffer> {
    return (await this.send('GET', path)).arrayBuffer();
  }

  private async send(method: string, path: string, body?: FormData | object): Promise<Response> {
    const headers: Record<string, string> = {};
    if (this.token) {
      headers['Authorization'] = `Bearer ${this.token}`;
    }
    if (body && !(body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
    }

    let response: Response;
    try {
      response = await fetch(API_URL + path, {
        method,
        headers,
        credentials: 'include',
        body: body && !(body instanceof FormData) ? JSON.stringify(body) : (body as FormData | undefined),
      });
    } catch {
      throw new ApiError('The photo service can’t be reached right now.', 0);
    }
    if (!response.ok) {
      const detail = (await response.json().catch(() => null))?.detail;
      throw new ApiError(describe(detail), response.status);
    }
    return response;
  }

  setAlbumKey(token: string): void {
    this.token = token;
    try {
      if (token) {
        localStorage.setItem(TOKEN_KEY, token);
      } else {
        localStorage.removeItem(TOKEN_KEY);
      }
    } catch {
      // Storage is blocked, so the album lasts until this tab closes.
    }
  }
}

/** Field errors arrive as a list, so name the first field that needs fixing. */
function describe(detail: unknown): string {
  if (typeof detail === 'string') {
    return detail;
  }
  const first = Array.isArray(detail) ? detail[0] : null;
  if (first?.msg) {
    const field = String(first.loc?.at(-1) ?? '').replaceAll('_', ' ');
    return `Check the ${field}: ${String(first.msg).replace('Value error, ', '')}`;
  }
  return 'Something went wrong. Please try again.';
}

function readToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) ?? '';
  } catch {
    return '';
  }
}
