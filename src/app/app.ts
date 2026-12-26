import { CommonModule } from '@angular/common';
import { Component, computed, effect, HostListener, inject, OnInit, signal } from '@angular/core';

import { Album, AlbumOwner, PlaceLookup, SharedAlbum } from './album';
import { AccountDialog } from './account-dialog';
import { Api } from './api';
import { GoodThings } from './good-things';
import { LinksMenu } from './links-menu';
import { describeReasons, Mood, PhotoItem } from './models';
import { NearbyPlaces } from './nearby-places';
import { Notes } from './notes';
import { AccountPage } from './pages/account-page';
import { AdminPage } from './pages/admin-page';
import { LifePage } from './pages/life-page';
import { ShopManage } from './pages/shop-manage';
import { ShopPage } from './pages/shop-page';
import { SocialsPage } from './pages/socials-page';
import { TasksPage } from './pages/tasks-page';
import { TermsPage } from './pages/terms-page';
import { Pet } from './pet';
import { PhotoPlaces } from './photo-places';
import { PhotoWeb, PreviewWeb } from './photo-web';
import { ProductList } from './product-list';
import { Purchases } from './purchases';
import { Reels } from './reels';
import { Role, Session, User } from './session';
import { ShareDialog } from './share-dialog';
import { ShopContact } from './shop-contact';
import { Work } from './ui';

type Theme = 'light' | 'dark';
/** What the gallery is showing right now. */
type View = 'samples' | 'album' | 'shared' | 'loading' | 'link-closed';

/** The page each kind of account starts from. */
const HOME: Record<Role, { page: string; label: string }> = {
  nft: { page: 'tasks', label: 'Tasks' },
  craft: { page: 'shop', label: 'My shop' },
  influencer: { page: 'socials', label: 'Socials' },
  regular: { page: 'lists', label: 'My lists' },
  admin: { page: 'admin', label: 'Admin' },
};

/** Pages only one kind of account can open. */
const OWNED: Record<string, Role> = { tasks: 'nft', shop: 'craft', socials: 'influencer', lists: 'regular', admin: 'admin' };

interface MoodOption {
  id: Mood | 'all';
  label: string;
  note: string;
}

@Component({
  selector: 'app-root',
  imports: [
    AccountDialog,
    AccountPage,
    AdminPage,
    CommonModule,
    GoodThings,
    LifePage,
    LinksMenu,
    NearbyPlaces,
    Notes,
    Pet,
    PhotoPlaces,
    PhotoWeb,
    PreviewWeb,
    ProductList,
    Purchases,
    Reels,
    ShareDialog,
    ShopContact,
    ShopManage,
    ShopPage,
    SocialsPage,
    TasksPage,
    TermsPage,
  ],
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

  private readonly samples: PhotoItem[] = [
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

  protected readonly api = inject(Api);
  protected readonly album = inject(Album);
  protected readonly session = inject(Session);
  protected readonly describeReasons = describeReasons;

  protected readonly shared = signal<SharedAlbum | null>(null);
  protected readonly loading = signal(false);
  protected readonly linkClosed = signal('');
  protected readonly albumError = signal('');
  protected readonly sharing = signal(false);

  protected readonly findPlaces = signal(false);
  protected readonly progress = signal<{ done: number; total: number } | null>(null);
  protected readonly uploadErrors = signal<string[]>([]);
  protected readonly notice = signal('');
  protected readonly confirmingDelete = signal(false);
  protected readonly deleting = signal(false);

  protected readonly signingIn = signal(false);
  protected readonly resetToken = signal('');
  protected readonly emailCheck = new Work();
  /** The address after the #, such as "tasks" or "shop=clay-and-co". */
  private readonly address = signal('');

  protected readonly home = computed(() => HOME[this.session.user()?.role ?? 'regular']);

  /** What to show instead of the gallery. */
  protected readonly page = computed(() => {
    const [name] = this.address().split('=');
    if (name === 'terms') {
      return 'terms';
    }
    if (!this.api.enabled) {
      return '';
    }
    if (name !== this.address()) {
      return name === 'shop' ? 'public-shop' : name === 'sold' ? 'sold' : '';
    }
    if (name !== 'account' && !(name in OWNED)) {
      return '';
    }
    const role = this.session.user()?.role;
    return role && (name === 'account' || OWNED[name] === role) ? name : 'closed';
  });
  /** True on anything someone was sent: a shared album, or a shop's page. */
  protected readonly invited = computed(() => /^(share|shop|sold)=/.test(this.address()));
  protected readonly shopSlug = computed(() => this.address().split('=')[1]?.split('&')[0] ?? '');
  protected readonly orderId = computed(() => /&order=([\w-]+)/.exec(this.address())?.[1] ?? '');

  protected readonly view = computed<View>(() => {
    if (this.loading()) return 'loading';
    if (this.linkClosed()) return 'link-closed';
    if (this.shared()) return 'shared';
    return this.album.photos().length ? 'album' : 'samples';
  });

  protected readonly photos = computed<PhotoItem[]>(() => {
    switch (this.view()) {
      case 'shared':
        return this.shared()!.photos;
      case 'album':
        return this.album.photos();
      case 'samples':
        return this.samples;
      default:
        return [];
    }
  });

  /** What fills the space beside an opened photo. Someone else's photos never join a visitor's web. */
  protected readonly beside = computed<'join' | 'web' | ''>(() => {
    if (!this.api.enabled || !this.session.ready()) return '';
    if (!this.session.user()) return 'join';
    return this.view() === 'shared' || this.session.user()!.role === 'admin' ? '' : 'web';
  });

  protected selectedMood: Mood | 'all' = 'all';
  protected selectedPhoto: PhotoItem | null = null;

  /** The shared album in the address, once it has loaded. */
  private readonly opened = computed(() => {
    const album = this.shared();
    return album && !this.linkClosed() && this.address() === `share=${album.slug}` ? album : null;
  });
  /** Whose pet to show: the album's own, or else yours. Nobody's until a shared album has loaded. */
  protected readonly pet = computed<{ owner: AlbumOwner | null } | null>(() => {
    const owner = this.opened()?.owner;
    if (owner?.pet && !owner.pet.mine) return { owner };
    if (!owner && this.address().startsWith('share=') && !this.linkClosed()) return null;
    const own = this.session.user()?.pet;
    return own && !own.hidden ? { owner: null } : null;
  });

  private readonly chosenTheme = signal<Theme | null>(null);
  /** Influencers and their albums start dark, and everyone else starts light. The button overrides it for this visit. */
  protected readonly theme = computed<Theme>(
    () => this.chosenTheme() ?? ((this.opened()?.owner.role ?? this.session.user()?.role) === 'influencer' ? 'dark' : 'light'),
  );

  constructor() {
    effect(() => {
      document.documentElement.dataset['theme'] = this.theme();
    });
  }

  ngOnInit(): void {
    if (this.api.enabled) {
      // The pet's default picture, including one the admin chose. The built-in file covers the sample-only site.
      const tab = document.querySelector<HTMLLinkElement>('link[rel="icon"]')!;
      tab.type = 'image/png';
      tab.href = this.api.src('/api/icon');
    }
    void this.start();
  }

  private async start(): Promise<void> {
    await this.session.load();
    await this.route();
  }

  protected onEntered(user: User): void {
    this.selectMood('all');
    if (this.page() === '' && !this.shared() && user.role !== 'regular') {
      location.hash = HOME[user.role].page;
    }
  }

  protected closeAccount(): void {
    this.signingIn.set(false);
    this.resetToken.set('');
  }

  protected get filteredPhotos(): PhotoItem[] {
    if (this.selectedMood === 'all') {
      return this.photos();
    }

    return this.photos().filter((photo) => photo.moods.includes(this.selectedMood as Mood));
  }

  protected get moodStory(): string {
    const selected = this.moodOptions.find((mood) => mood.id === this.selectedMood);
    return selected?.note ?? 'A curated thread through the trip';
  }

  protected countForMood(mood: Mood | 'all'): number {
    if (mood === 'all') {
      return this.photos().length;
    }

    return this.photos().filter((photo) => photo.moods.includes(mood)).length;
  }

  protected selectMood(mood: Mood | 'all'): void {
    this.selectedMood = mood;
    this.selectedPhoto = null;
  }

  protected openPhoto(photo: PhotoItem): void {
    this.selectedPhoto = photo;
    this.confirmingDelete.set(false);
  }

  protected photoId(photo: PhotoItem): string {
    return String(photo.id);
  }

  protected closePhoto(): void {
    this.selectedPhoto = null;
  }

  protected toggleTheme(): void {
    this.chosenTheme.set(this.theme() === 'dark' ? 'light' : 'dark');
  }

  protected async addPhotos(event: Event): Promise<void> {
    const input = event.target as HTMLInputElement;
    const files = Array.from(input.files ?? []);
    input.value = '';
    if (!files.length || this.progress()) {
      return;
    }

    this.uploadErrors.set([]);
    this.notice.set('');
    this.selectMood('all');
    const lookups: PlaceLookup[] = [];
    for (const [index, file] of files.entries()) {
      this.progress.set({ done: index, total: files.length });
      try {
        lookups.push(await this.album.upload(file, this.findPlaces()));
      } catch (error) {
        this.uploadErrors.update((errors) => [...errors, `${file.name}: ${(error as Error).message}`]);
      }
    }
    this.progress.set(null);
    this.notice.set(describeLookups(lookups));
  }

  protected async deletePhoto(photo: PhotoItem): Promise<void> {
    this.deleting.set(true);
    try {
      const copiesRemoved = await this.album.deletePhoto(photo.id);
      this.notice.set(
        copiesRemoved
          ? 'Photo deleted.'
          : 'Photo deleted. BasePic hasn’t confirmed deleting the shared copy yet, so this will be retried.',
      );
    } catch (error) {
      this.notice.set((error as Error).message);
    } finally {
      this.deleting.set(false);
      this.closePhoto();
    }
  }

  @HostListener('window:hashchange')
  protected onAddressChange(): void {
    void this.route();
    if (this.page()) {
      window.scrollTo(0, 0);
    }
  }

  /** Links from emails carry a one-time code, which is taken out of the address straight away. */
  private async route(): Promise<void> {
    const code = /^#(verify|reset)=([\w-]+)/.exec(location.hash);
    if (code) {
      history.replaceState(null, '', location.pathname + location.search);
      if (code[1] === 'reset') {
        this.resetToken.set(code[2]);
        this.signingIn.set(true);
      } else {
        void this.emailCheck.run(async () => {
          await this.api.request('POST', '/api/email/verify', { token: code[2] });
          await this.session.load();
        }, 'Your email is confirmed.');
      }
    }
    this.address.set(location.hash.slice(1));
    this.closePhoto();
    const role = this.session.user()?.role;
    if (role && role !== 'admin' && !this.album.loaded && (this.sharedSlug() || this.page())) {
      void this.album.load().catch(() => null); // the header lists their links on every page
    }
    if (this.sharedSlug() || !this.page()) {
      if (!this.sharedSlug()) {
        this.shared.set(null);
        this.linkClosed.set('');
      }
      await this.openFromAddress();
    }
  }

  /** In a shared album, page anchors would replace the share address, so move focus instead. */
  protected goToMain(event: Event, main: HTMLElement): void {
    if (this.sharedSlug()) {
      event.preventDefault();
      main.focus();
      main.scrollIntoView();
    }
  }

  protected leaveShared(): void {
    history.replaceState(null, '', location.pathname + location.search);
    this.selectMood('all');
    void this.route();
  }

  protected async openFromAddress(): Promise<void> {
    const slug = this.sharedSlug();
    const role = this.session.user()?.role;
    if (!slug && (!this.album.enabled || role === 'admin' || !(role || this.api.hasAlbumKey))) {
      return;
    }
    if (slug ? this.shared()?.slug === slug : this.album.loaded) {
      return;
    }

    this.albumError.set('');
    this.linkClosed.set('');
    this.loading.set(true);
    try {
      if (slug) {
        const album = await this.album.openShared(slug);
        this.selectMood(album.mood);
        this.shared.set(album);
      } else {
        await this.album.load();
      }
    } catch (error) {
      (slug ? this.linkClosed : this.albumError).set((error as Error).message);
    } finally {
      this.loading.set(false);
    }
  }

  private sharedSlug(): string {
    return this.album.enabled && location.hash.startsWith('#share=') ? location.hash.slice(7) : '';
  }

  @HostListener('document:keydown.escape')
  protected onEscape(): void {
    this.closePhoto();
  }
}

function describeLookups(lookups: PlaceLookup[]): string {
  const searched = lookups.filter((lookup) => lookup !== 'off').length;
  if (!searched) {
    return '';
  }
  const found = lookups.filter((lookup) => lookup === 'found').length;
  if (found) {
    return `Found public places for ${found} of ${searched} photo${searched === 1 ? '' : 's'}. Open a photo to recommend one.`;
  }
  return lookups.includes('unavailable')
    ? 'The place finder isn’t available right now. You can open a photo and search for its place later.'
    : 'No public places were found from these photos. Open a photo to search for its place by name.';
}
