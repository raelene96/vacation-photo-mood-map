import { inject, Injectable, signal } from '@angular/core';

import { Api, ApiError } from './api';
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

export interface SocialPage {
  id: string;
  platform: string;
  url: string;
  title: string;
  description: string;
  image: string | null;
  reels: number;
  status?: 'loading' | 'ready' | 'limited';
  note?: string;
}

export interface Product {
  id: string;
  title: string;
  description: string;
  price_cents: number;
  shipping_cents: number;
  stock: number;
  listed: boolean;
  image: string;
}

export interface ShopCard {
  slug: string;
  business_name: string;
  address: string;
  social_url: string;
  owner_name: string;
  email: string;
  phone: string;
  products: Product[];
  can_buy: boolean;
  test_mode: boolean;
}

/** What a shared album says about its owner. Names and contact details never appear, except a shop's own. */
export interface AlbumOwner {
  role: 'nft' | 'craft' | 'influencer' | 'regular';
  icon: string | null;
  socials: SocialPage[];
  reels: boolean;
  shop: ShopCard | null;
  /** Their pet as it looks now. Null if they hid it, or have no account. */
  pet: { version: string; mine: boolean } | null;
}

interface ApiSharedAlbum {
  owner: AlbumOwner;
  mood: Mood | 'all';
  expires_at: string;
  photos: Omit<ApiPhoto, 'id' | 'created_at' | 'reasons' | 'places'>[];
}

export interface SharedAlbum {
  slug: string;
  owner: AlbumOwner;
  mood: Mood | 'all';
  expiresAt: string;
  photos: PhotoItem[];
}

const DATE_FORMAT = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' });

/** Talks to the API and holds the album that belongs to this browser. */
@Injectable({ providedIn: 'root' })
export class Album {
  private readonly api = inject(Api);

  readonly enabled = this.api.enabled;
  readonly photos = signal<PhotoItem[]>([]);
  readonly shares = signal<ShareLink[]>([]);

  /** True once a signed-in account or an anonymous key owns this album. */
  private owned = false;

  get loaded(): boolean {
    return this.owned;
  }

  /** Forgets everything, for example after signing out. */
  clear(): void {
    this.owned = false;
    this.photos.set([]);
    this.shares.set([]);
  }

  async load(): Promise<void> {
    try {
      const [photos, shares] = await Promise.all([
        this.request<ApiPhoto[]>('GET', '/api/photos'),
        this.request<ShareLink[]>('GET', '/api/shares'),
      ]);
      this.photos.set(photos.map(toPhotoItem));
      this.shares.set(shares);
      this.owned = true;
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        this.api.setAlbumKey('');
      }
      throw error;
    }
  }

  async upload(file: File, findPlaces: boolean): Promise<PlaceLookup> {
    if (!this.owned && !this.api.hasAlbumKey) {
      this.api.setAlbumKey((await this.request<{ token: string }>('POST', '/api/workspaces')).token);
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
  nearbyPlaces(lat: number, lon: number, explore = false): Promise<NearbyPlace[]> {
    return this.request('POST', '/api/places/nearby', { lat: +lat.toFixed(2), lon: +lon.toFixed(2), explore });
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
      slug,
      owner: album.owner,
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

  private request<T>(method: string, path: string, body?: FormData | object): Promise<T> {
    return this.api.request(method, path, body);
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
