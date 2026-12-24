import { Injectable, signal } from '@angular/core';

import { API_URL } from './config';
import { Mood, NearbyPlace, PhotoItem, PhotoType, PlaceMatch, PrivacyReason, ShareLink } from './models';

interface ApiPhoto {
  id: string;
  title: string;
  type: PhotoType;
  moods: Mood[];
  colors: string[];
  caption: string;
  src: string;
  created_at: string;
  reasons: PrivacyReason[];
  places: PlaceMatch[];
}

/** 'unavailable' means the place finder didn't answer. The photo is still added. */
export type PlaceLookup = 'off' | 'found' | 'none' | 'no_location' | 'unavailable';

interface ApiSharedAlbum {
  mood: Mood | 'all';
  expires_at: string;
  photos: Omit<ApiPhoto, 'id' | 'created_at' | 'reasons' | 'places'>[];
}

export interface SharedAlbum {
  mood: Mood | 'all';
  expiresAt: string;
  photos: PhotoItem[];
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

const TOKEN_KEY = 'moodmap-album';
const DATE_FORMAT = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' });

/** Talks to the API and holds the album that belongs to this browser. */
@Injectable({ providedIn: 'root' })
export class Album {
  readonly enabled = API_URL !== '';
  readonly photos = signal<PhotoItem[]>([]);
  readonly shares = signal<ShareLink[]>([]);

  private token = readToken();

  get exists(): boolean {
    return this.token !== '';
  }

  async load(): Promise<void> {
    if (!this.token) {
      return;
    }
    try {
      const [photos, shares] = await Promise.all([
        this.request<ApiPhoto[]>('GET', '/api/photos'),
        this.request<ShareLink[]>('GET', '/api/shares'),
      ]);
      this.photos.set(photos.map(toPhotoItem));
      this.shares.set(shares);
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        this.setToken('');
      }
      throw error;
    }
  }

  async upload(file: File, findPlaces: boolean): Promise<PlaceLookup> {
    if (!this.token) {
      this.setToken((await this.request<{ token: string }>('POST', '/api/workspaces')).token);
    }
    const form = new FormData();
    form.append('image', file);
    form.append('find_places', String(findPlaces));
    const { place_lookup, ...photo } = await this.request<ApiPhoto & { place_lookup: PlaceLookup }>(
      'POST',
      '/api/photos',
      form,
    );
    this.photos.update((photos) => [...photos, toPhotoItem(photo)]);
    return place_lookup;
  }

  searchPlaces(name: string): Promise<PlaceMatch[]> {
    return this.request('POST', '/api/places/search', { name });
  }

  async setRecommended(id: PhotoItem['id'], placeId: string, recommended: boolean): Promise<void> {
    const places = await this.request<PlaceMatch[]>(
      recommended ? 'PUT' : 'DELETE',
      `/api/photos/${id}/places/${placeId}`,
    );
    this.photos.update((photos) => photos.map((photo) => (photo.id === id ? { ...photo, places } : photo)));
  }

  /** Sends a position rounded to about 1 km. Exact distances are worked out in the browser. */
  nearbyPlaces(lat: number, lon: number): Promise<NearbyPlace[]> {
    return this.request('POST', '/api/places/nearby', { lat: +lat.toFixed(2), lon: +lon.toFixed(2) });
  }

  /** Resolves to false when BasePic hasn't confirmed removing a shared copy yet. */
  async deletePhoto(id: PhotoItem['id']): Promise<boolean> {
    const result = await this.request<{ copies_removed: boolean }>('DELETE', `/api/photos/${id}`);
    this.photos.update((photos) => photos.filter((photo) => photo.id !== id));
    this.shares.set(await this.request<ShareLink[]>('GET', '/api/shares'));
    return result.copies_removed;
  }

  async share(photoIds: PhotoItem['id'][], mood: Mood | 'all', days: number): Promise<ShareLink> {
    const link = await this.request<ShareLink>('POST', '/api/shares', {
      photo_ids: photoIds,
      mood,
      expires_in_days: days,
    });
    this.shares.update((shares) => [link, ...shares]);
    return link;
  }

  async stopSharing(slug: string): Promise<boolean> {
    const result = await this.request<{ copies_removed: boolean }>('DELETE', `/api/shares/${slug}`);
    this.shares.update((shares) => shares.filter((share) => share.slug !== slug));
    return result.copies_removed;
  }

  async openShared(slug: string): Promise<SharedAlbum> {
    const album = await this.request<ApiSharedAlbum>('GET', `/api/shared/${encodeURIComponent(slug)}`);
    return {
      mood: album.mood,
      expiresAt: formatDate(album.expires_at),
      photos: album.photos.map((photo, index) => ({
        ...photo,
        id: index + 1,
        aiCaption: photo.caption,
        location: 'Shared photo',
        date: '',
      })),
    };
  }

  private async request<T>(method: string, path: string, body?: FormData | object): Promise<T> {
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
        body: body && !(body instanceof FormData) ? JSON.stringify(body) : (body as FormData | undefined),
      });
    } catch {
      throw new ApiError('The photo service can’t be reached right now.', 0);
    }
    if (!response.ok) {
      const detail = (await response.json().catch(() => null))?.detail;
      throw new ApiError(
        typeof detail === 'string' ? detail : 'Something went wrong. Please try again.',
        response.status,
      );
    }
    return response.json() as Promise<T>;
  }

  private setToken(token: string): void {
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

export function formatDate(iso: string): string {
  return DATE_FORMAT.format(new Date(iso));
}

function toPhotoItem(photo: ApiPhoto): PhotoItem {
  return {
    ...photo,
    aiCaption: photo.caption,
    location: 'Your photo',
    date: `Added ${formatDate(photo.created_at)}`,
  };
}

function readToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) ?? '';
  } catch {
    return '';
  }
}
