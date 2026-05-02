import { CommonModule } from '@angular/common';
import { Component, HostListener, OnInit } from '@angular/core';

type Mood = 'calm' | 'awe' | 'playful' | 'reflective' | 'textured' | 'surreal';
type PhotoType = 'nature' | 'art' | 'architecture' | 'detail';
type Theme = 'light' | 'dark';

interface PhotoItem {
  id: number;
  title: string;
  src: string;
  location: string;
  date: string;
  type: PhotoType;
  moods: Mood[];
  colors: string[];
  aiCaption: string;
}

interface MoodOption {
  id: Mood | 'all';
  label: string;
  note: string;
}

@Component({
  selector: 'app-root',
  imports: [CommonModule],
  templateUrl: './app.html',
  styleUrl: './app.css',
})
export class App implements OnInit {
  protected readonly moodOptions: MoodOption[] = [
    { id: 'all', label: 'All memories', note: 'Full trip' },
    { id: 'calm', label: 'Calm', note: 'Water, shade, quiet paths' },
    { id: 'awe', label: 'Awe', note: 'Wide views and scale' },
    { id: 'playful', label: 'Playful', note: 'Color, movement, surprises' },
    { id: 'reflective', label: 'Reflective', note: 'Slow looking' },
    { id: 'textured', label: 'Textured', note: 'Stone, bark, brushwork' },
    { id: 'surreal', label: 'Surreal', note: 'Dreamlike fragments' },
  ];

  protected readonly photos: PhotoItem[] = [
    {
      id: 1,
      title: 'Mist over the fern trail',
      src: 'https://images.unsplash.com/photo-1448375240586-882707db888b?auto=format&fit=crop&w=1200&q=80',
      location: 'Cloud forest path',
      date: 'Day 1',
      type: 'nature',
      moods: ['calm', 'reflective', 'textured'],
      colors: ['sage', 'moss', 'pearl'],
      aiCaption: 'A quiet green corridor where the trip slows down and starts to breathe.',
    },
    {
      id: 2,
      title: 'Museum wall in afternoon light',
      src: 'https://images.unsplash.com/photo-1564399579883-451a5d44ec08?auto=format&fit=crop&w=1200&q=80',
      location: 'Modern art wing',
      date: 'Day 2',
      type: 'art',
      moods: ['reflective', 'textured'],
      colors: ['ochre', 'chalk', 'charcoal'],
      aiCaption: 'A study in warm plaster, shadow, and the way a room can frame attention.',
    },
    {
      id: 3,
      title: 'High ridge after the rain',
      src: 'https://images.unsplash.com/photo-1500530855697-b586d89ba3ee?auto=format&fit=crop&w=1200&q=80',
      location: 'Western overlook',
      date: 'Day 3',
      type: 'nature',
      moods: ['awe', 'calm'],
      colors: ['pine', 'slate', 'cloud'],
      aiCaption: 'A wide-open pause, all distance and weather, with the valley washed clean.',
    },
    {
      id: 4,
      title: 'Tiles like little waves',
      src: 'https://images.unsplash.com/photo-1524230572899-a752b3835840?auto=format&fit=crop&w=1200&q=80',
      location: 'Old market arcade',
      date: 'Day 4',
      type: 'architecture',
      moods: ['playful', 'textured', 'surreal'],
      colors: ['cobalt', 'cream', 'terracotta'],
      aiCaption: 'Pattern turns the walkway into water, and every step feels slightly animated.',
    },
    {
      id: 5,
      title: 'Sculpture garden shadow',
      src: 'https://images.unsplash.com/photo-1545987796-200677ee1011?auto=format&fit=crop&w=1200&q=80',
      location: 'Courtyard garden',
      date: 'Day 5',
      type: 'art',
      moods: ['surreal', 'reflective', 'awe'],
      colors: ['basalt', 'olive', 'bone'],
      aiCaption: 'A shape that seems still at first, then keeps changing as the sun moves.',
    },
    {
      id: 6,
      title: 'Bright boats by the pier',
      src: 'https://images.unsplash.com/photo-1500534314209-a25ddb2bd429?auto=format&fit=crop&w=1200&q=80',
      location: 'Harbor walk',
      date: 'Day 6',
      type: 'detail',
      moods: ['playful', 'calm'],
      colors: ['coral', 'sea glass', 'linen'],
      aiCaption: 'Small flashes of color turn a practical dock into the happiest page of the trip.',
    },
  ];

  protected selectedMood: Mood | 'all' = 'all';
  protected selectedPhoto: PhotoItem | null = null;
  protected theme: Theme = 'light';

  ngOnInit(): void {
    this.theme = window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
    this.applyTheme();
  }

  protected get filteredPhotos(): PhotoItem[] {
    if (this.selectedMood === 'all') {
      return this.photos;
    }

    return this.photos.filter((photo) => photo.moods.includes(this.selectedMood as Mood));
  }

  protected get moodStory(): string {
    const selected = this.moodOptions.find((mood) => mood.id === this.selectedMood);
    return selected?.note ?? 'A curated thread through the trip';
  }

  protected countForMood(mood: Mood | 'all'): number {
    if (mood === 'all') {
      return this.photos.length;
    }

    return this.photos.filter((photo) => photo.moods.includes(mood)).length;
  }

  protected selectMood(mood: Mood | 'all'): void {
    this.selectedMood = mood;
    this.selectedPhoto = null;
  }

  protected openPhoto(photo: PhotoItem): void {
    this.selectedPhoto = photo;
  }

  protected closePhoto(): void {
    this.selectedPhoto = null;
  }

  protected toggleTheme(): void {
    this.theme = this.theme === 'dark' ? 'light' : 'dark';
    this.applyTheme();
  }

  @HostListener('document:keydown.escape')
  protected onEscape(): void {
    this.closePhoto();
  }

  private applyTheme(): void {
    document.documentElement.dataset['theme'] = this.theme;
  }
}
