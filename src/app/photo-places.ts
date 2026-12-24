import { Component, computed, inject, input, signal } from '@angular/core';

import { Album } from './album';
import { PhotoItem, PlaceMatch } from './models';

/** Lets the owner recommend a public place that one of their photos shows. */
@Component({
  selector: 'app-photo-places',
  templateUrl: './photo-places.html',
  styleUrl: './places.css',
})
export class PhotoPlaces {
  readonly photoId = input.required<PhotoItem['id']>();

  private readonly album = inject(Album);

  protected readonly places = computed(
    () => this.album.photos().find((photo) => photo.id === this.photoId())?.places ?? [],
  );
  protected readonly results = signal<PlaceMatch[] | null>(null);
  protected readonly busy = signal(false);
  protected readonly searching = signal(false);
  protected readonly message = signal('');

  protected async search(event: Event, name: string): Promise<void> {
    event.preventDefault();
    if (name.trim().length < 2) {
      this.message.set('Type at least two letters of the place’s name.');
      return;
    }
    this.searching.set(true);
    await this.run(async () => {
      this.results.set(null);
      this.results.set(await this.album.searchPlaces(name.trim()));
    });
    this.searching.set(false);
  }

  protected async setRecommended(place: PlaceMatch, recommended: boolean): Promise<void> {
    await this.run(async () => {
      await this.album.setRecommended(this.photoId(), place.id, recommended);
      this.results.set(null);
      this.message.set(
        recommended ? `You’re recommending ${place.name}.` : `You stopped recommending ${place.name}.`,
      );
    });
  }

  private async run(action: () => Promise<void>): Promise<void> {
    this.busy.set(true);
    this.message.set('');
    try {
      await action();
    } catch (error) {
      this.message.set((error as Error).message);
    } finally {
      this.busy.set(false);
    }
  }
}
