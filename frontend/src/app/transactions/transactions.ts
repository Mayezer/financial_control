import { HttpErrorResponse } from '@angular/common/http';
import { Component, DestroyRef, inject, output, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { forkJoin, timeout } from 'rxjs';
import { Category, CategoryService } from '../categories/category.service';
import { CalendarContext, Transaction, TransactionInput, TransactionService } from './transaction.service';
import { formatAmount, parseAmount, validMovementDate } from './transaction-values';

type Field = 'type' | 'amount' | 'categoryId' | 'movementDate' | 'description';
type Form = Record<Field, string>;
type Errors = Partial<Form>;
type Pending = { key: string; input: TransactionInput };
const PENDING_KEY = 'financial-control.pending-transaction';

@Component({
  selector: 'app-transactions',
  templateUrl: './transactions.html',
})
export class Transactions {
  readonly created = output<void>();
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
  readonly pending = signal<Pending | null>(null);
  readonly recoveryBlocked = signal(false);
  readonly formatAmount = formatAmount;

  constructor() {
    try {
      const stored = sessionStorage.getItem(PENDING_KEY);
      if (stored) {
        const pending: Pending = JSON.parse(stored);
        if (typeof pending.key !== 'string' || !pending.input ||
            !['type', 'amount', 'movementDate', 'description'].every((field) =>
              typeof pending.input[field as keyof TransactionInput] === 'string') ||
            typeof pending.input.categoryId !== 'number') throw new Error('Invalid pending transaction');
        this.pending.set(pending);
        this.form.set({ ...pending.input, categoryId: String(pending.input.categoryId) });
      }
    } catch {
      this.recoveryBlocked.set(true);
      this.saveError.set('Não foi possível recuperar a tentativa pendente desta aba. Recarregue a página com o armazenamento da sessão disponível.');
    }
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
    if (this.pending() || this.saving()) return;
    this.form.update((form) => ({ ...form, [field]: value }));
    this.errors.update((errors) => ({ ...errors, [field]: '' }));
    this.saved.set(null);
  }

  save(event: Event): void {
    event.preventDefault();
    if (this.pending() || this.recoveryBlocked() || this.saving() || this.loading() || this.loadError() || !this.categories().length) return;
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
        const pending = { key: crypto.randomUUID(), input: { ...form, amount: amount!, categoryId: Number(form.categoryId) } };
        try {
          sessionStorage.setItem(PENDING_KEY, JSON.stringify(pending));
        } catch {
          this.saving.set(false);
          this.saveError.set('Não foi possível preservar a tentativa nesta aba. Habilite o armazenamento da sessão e tente novamente. Nenhum lançamento foi enviado.');
          return;
        }
        this.pending.set(pending);
        this.send(pending);
      },
      error: () => {
        this.saving.set(false);
        this.saveError.set('Não foi possível verificar a data atual. Seus campos foram mantidos. Confira os serviços locais e tente novamente.');
      },
    });
  }

  retry(): void {
    const pending = this.pending();
    if (pending && !this.saving()) {
      this.saving.set(true);
      this.saveError.set('');
      this.send(pending);
    }
  }

  private clearPending(): void {
    try { sessionStorage.removeItem(PENDING_KEY); } catch { /* A cópia antiga só pode repetir a mesma identidade. */ }
    this.pending.set(null);
  }

  private send(pending: Pending): void {
    this.service.create(pending.input, pending.key)
      .pipe(timeout(15000), takeUntilDestroyed(this.destroyRef)).subscribe({
        next: (saved) => {
          this.clearPending();
          this.saved.set(saved);
          this.form.set({ type: '', amount: '', categoryId: '', movementDate: '', description: '' });
          this.saving.set(false);
          this.created.emit();
        },
        error: (error: HttpErrorResponse) => {
          this.saving.set(false);
          if (error.status === 400 || error.status === 409) {
            this.clearPending();
            if (error.status === 400 && error.error?.fields && Object.keys(error.error.fields).length) {
              this.errors.set(error.error.fields);
            } else {
              this.saveError.set(error.status === 409
                ? 'Esta solicitação já foi usada com outros dados. Nenhum novo lançamento foi criado. Revise os campos antes de salvar um novo lançamento.'
                : 'O cadastro foi rejeitado. Confira os campos antes de tentar novamente.');
            }
          } else {
            this.saveError.set('Não foi possível confirmar o lançamento. Use Confirmar lançamento pendente para tentar novamente com segurança.');
          }
        },
      });
  }
}
