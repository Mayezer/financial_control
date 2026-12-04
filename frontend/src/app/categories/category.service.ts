import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';

export interface Category {
  id: number;
  name: string;
}

@Injectable({ providedIn: 'root' })
export class CategoryService {
  private readonly http = inject(HttpClient);

  list() {
    return this.http.get<Category[]>('/api/categories');
  }

  create(name: string) {
    return this.http.post<Category>('/api/categories', { name });
  }

  rename(id: number, name: string) {
    return this.http.put<Category>(`/api/categories/${id}`, { name });
  }
}
