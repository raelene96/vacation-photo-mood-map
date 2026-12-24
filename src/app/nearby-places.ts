import { Component, computed, inject, signal } from '@angular/core';

import { Album } from './album';
import { NearbyPlace } from './models';

const KM_PER_MILE = 1.609344;
const usesMiles = /-(US|GB|LR|MM)\b/i.test(navigator.language);

/** Shows places other people recommended close to where the visitor is. */
@Component({
  selector: 'app-nearby-places',
  templateUrl: './nearby-places.html',
  styleUrl: './places.css',
})
export class NearbyPlaces {
  private readonly album = inject(Album);

  protected readonly unit = usesMiles ? 'mi' : 'km';
  protected readonly radii = usesMiles ? [1, 3, 10] : [2, 5, 15];
  protected readonly radius = signal(this.radii[1]);
  protected readonly locating = signal(false);
  protected readonly message = signal('');
  private readonly places = signal<(NearbyPlace & { distance: number })[] | null>(null);

  protected readonly visible = computed(
    () => this.places()?.filter((place) => place.distance <= this.radius()) ?? null,
  );

  protected async find(): Promise<void> {
    this.locating.set(true);
    this.message.set('');
    this.places.set(null);
    try {
      const { latitude, longitude } = await currentPosition();
      const found = await this.album.nearbyPlaces(latitude, longitude);
      this.places.set(
        found
          .map((place) => ({
            ...place,
            distance: distanceKm(latitude, longitude, place.lat, place.lon) / (usesMiles ? KM_PER_MILE : 1),
          }))
          .sort((a, b) => a.distance - b.distance),
      );
    } catch (error) {
      this.message.set((error as Error).message);
    } finally {
      this.locating.set(false);
    }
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
      (error) =>
        reject(
          new Error(
            error.code === error.PERMISSION_DENIED
              ? 'Location is turned off for this site. Allow it in your browser settings, then try again.'
              : 'Your location couldn’t be found. Please try again.',
          ),
        ),
      { timeout: 15000, maximumAge: 300000 },
    );
  });
}

function distanceKm(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const radians = Math.PI / 180;
  const a =
    Math.sin(((lat2 - lat1) * radians) / 2) ** 2 +
    Math.cos(lat1 * radians) * Math.cos(lat2 * radians) * Math.sin(((lon2 - lon1) * radians) / 2) ** 2;
  return 12742 * Math.asin(Math.min(1, Math.sqrt(a)));
}
