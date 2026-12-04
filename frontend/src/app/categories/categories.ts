import { HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Category, CategoryService } from './category.service';

@Component({
  selector: 'app-categories',
  templateUrl: './categories.html',
})
export class Categories {
  private readonly service = inject(CategoryService);
  private readonly destroyRef = inject(DestroyRef);
  readonly categories = signal<Category[]>([]);
  readonly loading = signal(true);
  readonly loadError = signal(false);
  readonly saving = signal(false);
  readonly editingId = signal<number | null>(null);
  readonly name = signal('');
  readonly nameError = signal('');
  readonly saveError = signal('');
  readonly notice = signal('');

  constructor() {
    this.load();
  }

  load(): void {
    if (this.saving()) return;
    this.loading.set(true);
    this.loadError.set(false);
    this.service.list().pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: (categories) => {
        this.categories.set(categories);
        this.loading.set(false);
      },
      error: () => {
        this.loadError.set(true);
        this.loading.set(false);
      },
    });
  }

  edit(category: Category, input: HTMLInputElement): void {
    if (this.saving()) return;
    this.editingId.set(category.id);
    this.name.set(category.name);
    this.clearMessages();
    input.focus();
  }

  cancel(): void {
    if (this.saving()) return;
    this.editingId.set(null);
    this.name.set('');
    this.clearMessages();
  }

  save(event: Event): void {
    event.preventDefault();
    if (this.saving() || this.loading() || this.loadError()) return;
    this.clearMessages();
    const name = this.name().trim();
    if (!name) {
      this.nameError.set('Informe o nome da categoria.');
      return;
    }
    const id = this.editingId();
    this.saving.set(true);
    const request = id === null ? this.service.create(name) : this.service.rename(id, name);
    request.pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: (saved) => {
        this.categories.update((categories) =>
          [...categories.filter((category) => category.id !== saved.id), saved]
            .sort((a, b) => a.name.localeCompare(b.name, 'pt-BR')));
        this.editingId.set(null);
        this.name.set('');
        this.saving.set(false);
        this.notice.set(id === null ? 'Categoria criada.' : 'Categoria renomeada.');
      },
      error: (error: HttpErrorResponse) => {
        this.saving.set(false);
        if (error.status === 400 && error.error?.field === 'name') {
          this.nameError.set('Informe o nome da categoria.');
        } else if (error.status === 404) {
          this.saveError.set('Categoria não encontrada. Atualize a lista e tente novamente.');
        } else {
          this.saveError.set('Não foi possível confirmar a alteração. Confira os serviços locais e atualize a lista antes de tentar novamente.');
        }
      },
    });
  }

  private clearMessages(): void {
    this.nameError.set('');
    this.saveError.set('');
    this.notice.set('');
  }
}
