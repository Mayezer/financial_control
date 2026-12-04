import { HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { forkJoin } from 'rxjs';
import { Category, CategoryService } from '../categories/category.service';
import { CalendarContext, Transaction, TransactionService } from './transaction.service';
import { formatAmount, parseAmount, validMovementDate } from './transaction-values';

type Field = 'type' | 'amount' | 'categoryId' | 'movementDate' | 'description';
type Form = Record<Field, string>;
type Errors = Partial<Form>;

@Component({
  selector: 'app-transactions',
  templateUrl: './transactions.html',
})
export class Transactions {
  private readonly service = inject(TransactionService);
  private readonly categoryService = inject(CategoryService);
  private readonly destroyRef = inject(DestroyRef);
  readonly categories = signal<Category[]>([]);
  readonly context = signal<CalendarContext | null>(null);
  readonly loading = signal(true);
  readonly loadError = signal(false);
  readonly saving = signal(false);
  readonly form = signal<Form>({ type: '', amount: '', categoryId: '', movementDate: '', description: '' });
  readonly errors = signal<Errors>({});
  readonly saveError = signal('');
  readonly saved = signal<Transaction | null>(null);
  readonly formatAmount = formatAmount;

  constructor() {
    this.load();
  }

  load(): void {
    if (this.saving()) return;
    this.loading.set(true);
    this.loadError.set(false);
    forkJoin({ categories: this.categoryService.list(), context: this.service.context() })
      .pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
        next: ({ categories, context }) => {
          this.categories.set(categories);
          this.context.set(context);
          this.loading.set(false);
        },
        error: () => {
          this.loadError.set(true);
          this.loading.set(false);
        },
      });
  }

  change(field: Field, value: string): void {
    this.form.update((form) => ({ ...form, [field]: value }));
    this.errors.update((errors) => ({ ...errors, [field]: '' }));
    this.saved.set(null);
  }

  save(event: Event): void {
    event.preventDefault();
    if (this.saving() || this.loading() || this.loadError() || !this.categories().length) return;
    this.saved.set(null);
    this.saveError.set('');
    const form = this.form();
    const amount = parseAmount(form.amount);
    const errors: Errors = {};
    if (!['INCOME', 'EXPENSE'].includes(form.type)) errors.type = 'Selecione Entrada ou Saída.';
    if (amount === null) errors.amount = 'Informe um valor maior que zero, com até duas casas decimais.';
    if (!this.categories().some((category) => String(category.id) === form.categoryId)) {
      errors.categoryId = 'Selecione uma categoria existente.';
    }
    if (!validMovementDate(form.movementDate)) errors.movementDate = 'Informe uma data válida.';
    this.errors.set(errors);
    if (Object.keys(errors).length) return;

    this.saving.set(true);
    // Atualiza o calendário antes de salvar, inclusive se a tela ficou aberta durante a virada do dia.
    this.service.context().pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
      next: (context) => {
        this.context.set(context);
        if (form.movementDate > context.today) {
          this.errors.set({ movementDate: 'A data não pode estar no futuro.' });
          this.saving.set(false);
          return;
        }
        this.service.create({ ...form, amount: amount!, categoryId: Number(form.categoryId) })
          .pipe(takeUntilDestroyed(this.destroyRef)).subscribe({
            next: (saved) => {
              this.saved.set(saved);
              this.form.set({ type: '', amount: '', categoryId: '', movementDate: '', description: '' });
              this.saving.set(false);
            },
            error: (error: HttpErrorResponse) => {
              this.saving.set(false);
              if (error.status === 400 && error.error?.fields && Object.keys(error.error.fields).length) {
                this.errors.set(error.error.fields);
              } else {
                this.saveError.set('Não foi possível confirmar o lançamento. Seus campos foram mantidos. Confira os serviços locais antes de tentar novamente.');
              }
            },
          });
      },
      error: () => {
        this.saving.set(false);
        this.saveError.set('Não foi possível verificar a data atual. Seus campos foram mantidos. Confira os serviços locais e tente novamente.');
      },
    });
  }
}
