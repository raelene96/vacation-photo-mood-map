import { Component, input } from '@angular/core';

import { Work } from './ui';

/** Says how the last action went. */
@Component({
  selector: 'app-notes',
  template: `
    <div aria-live="polite">
      @if (work().error()) {
        <p class="message message--error" data-testid="text-error">{{ work().error() }}</p>
      } @else if (work().done()) {
        <p class="message" data-testid="text-done">{{ work().done() }}</p>
      }
    </div>
  `,
})
export class Notes {
  readonly work = input.required<Work>();
}
