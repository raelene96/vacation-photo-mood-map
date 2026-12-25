import { Component, computed, inject, OnDestroy, signal } from '@angular/core';

import { Album } from './album';
import { NearbyPlace } from './models';

const KM_PER_MILE = 1.609344;
/** How far someone travels before the list refreshes in route mode. */
const REFRESH_KM = 0.5;
const usesMiles = /-(US|GB|LR|MM)\b/i.test(navigator.language);

interface Point {
  lat: number;
  lon: number;
}

/** Good places close to where the visitor is, refreshed as they move if they want. */
@Component({
  selector: 'app-nearby-places',
  templateUrl: './nearby-places.html',
  styleUrl: './places.css',
})
export class NearbyPlaces implements OnDestroy {
  private readonly album = inject(Album);

  protected readonly unit = usesMiles ? 'mi' : 'km';
  protected readonly radii = usesMiles ? [1, 3, 10] : [2, 5, 15];
  protected readonly radius = signal(this.radii[1]);
  protected readonly locating = signal(false);
  protected readonly message = signal('');
  /** True while the list follows the visitor along their route. */
  protected readonly following = signal(false);
  private readonly places = signal<NearbyPlace[] | null>(null);
  private readonly position = signal<Point | null>(null);
  /** Which way the visitor is heading, once they've moved far enough to tell. */
  private readonly heading = signal<Point | null>(null);
  private watch = 0;
  private lastFetch: Point | null = null;

  protected readonly visible = computed(() => {
    const here = this.position();
    const heading = this.heading();
    return (
      this.places()
        ?.map((place) => ({
          ...place,
          distance: here ? distanceKm(here, place) / (usesMiles ? KM_PER_MILE : 1) : 0,
          ahead: !!(here && heading) && isAhead(here, heading, place),
        }))
        .filter((place) => place.distance <= this.radius())
        .sort((a, b) => Number(b.ahead) - Number(a.ahead) || a.distance - b.distance) ?? null
    );
  });

  ngOnDestroy(): void {
    this.stop();
  }

  protected async find(): Promise<void> {
    this.locating.set(true);
    this.message.set('');
    this.places.set(null);
    try {
      const { latitude, longitude } = await currentPosition();
      await this.refresh({ lat: latitude, lon: longitude });
    } catch (error) {
      this.message.set((error as Error).message);
    } finally {
      this.locating.set(false);
    }
  }

  protected follow(): void {
    if (this.following()) {
      this.stop();
      return;
    }
    if (!navigator.geolocation) {
      this.message.set('This browser can’t share your location.');
      return;
    }
    this.message.set('');
    this.following.set(true);
    this.watch = navigator.geolocation.watchPosition(
      ({ coords }) => void this.moved({ lat: coords.latitude, lon: coords.longitude }),
      (error) => {
        this.message.set(describeProblem(error));
        if (error.code === error.PERMISSION_DENIED) {
          this.stop();
        }
      },
      { enableHighAccuracy: true, maximumAge: 15000 },
    );
  }

  private stop(): void {
    if (this.following()) {
      navigator.geolocation.clearWatch(this.watch);
      this.following.set(false);
    }
  }

  private async moved(to: Point): Promise<void> {
    this.message.set('');
    if (this.lastFetch && distanceKm(this.lastFetch, to) < REFRESH_KM) {
      this.position.set(to);
      return;
    }
    if (this.lastFetch) {
      this.heading.set({ lat: to.lat - this.lastFetch.lat, lon: to.lon - this.lastFetch.lon });
    }
    try {
      await this.refresh(to);
    } catch (error) {
      this.message.set((error as Error).message);
    }
  }

  private async refresh(at: Point): Promise<void> {
    this.lastFetch = at;
    this.position.set(at);
    this.places.set(await this.album.nearbyPlaces(at.lat, at.lon, true));
  }

  protected directions(place: NearbyPlace): string {
    return `https://www.google.com/maps/dir/?api=1&destination=${place.lat},${place.lon}`;
  }
}

function currentPosition(): Promise<GeolocationCoordinates> {
  return new Promise((resolve, reject) => {
    if (!navigator.geolocation) {
      reject(new Error('This browser can’t share your location.'));
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (position) => resolve(position.coords),
      (error) => reject(new Error(describeProblem(error))),
      { timeout: 15000, maximumAge: 300000 },
    );
  });
}

function describeProblem(error: GeolocationPositionError): string {
  return error.code === error.PERMISSION_DENIED
    ? 'Location is turned off for this site. Allow it in your browser settings, then try again.'
    : 'Your location couldn’t be found. Please try again.';
}

function isAhead(here: Point, heading: Point, place: Point): boolean {
  const squash = Math.cos((here.lat * Math.PI) / 180) ** 2;
  return (place.lat - here.lat) * heading.lat + (place.lon - here.lon) * heading.lon * squash > 0;
}

function distanceKm(from: Point, to: Point): number {
  const radians = Math.PI / 180;
  const a =
    Math.sin(((to.lat - from.lat) * radians) / 2) ** 2 +
    Math.cos(from.lat * radians) * Math.cos(to.lat * radians) * Math.sin(((to.lon - from.lon) * radians) / 2) ** 2;
  return 12742 * Math.asin(Math.min(1, Math.sqrt(a)));
}
