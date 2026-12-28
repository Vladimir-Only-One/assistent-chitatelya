export type BookFormat = 'txt' | 'epub' | 'pdf'
export type BookStatus = 'queued' | 'processing' | 'ready' | 'failed' | 'deleting' | 'delete_failed'

export interface Book {
  id: string
  title: string
  author: string
  edition: string | null
  language: string | null
  format: BookFormat
  original_name: string
  size_bytes: number
  sha256: string
  status: BookStatus
  error_code: string | null
  version: number
  source_metadata: Record<string, string>
  updated_at: string
}

export interface Section {
  id: string
  position: number
  heading: string | null
  page_number: number | null
  chars: number
}

export interface BookDetail extends Book { sections: Section[] }
export interface SectionText extends Section { content: string; offset: number }

export const statusLabels: Record<BookStatus, string> = {
  queued: 'Ожидает обработки', processing: 'Обрабатывается', ready: 'Готова', failed: 'Ошибка обработки',
  deleting: 'Удаляется', delete_failed: 'Ошибка удаления',
}

export const bookErrors: Record<string, string> = {
  book_format: 'Поддерживаются TXT, EPUB и PDF. Проверьте формат файла.',
  book_size: 'Файл превышает допустимый размер.',
  book_encoding: 'TXT должен быть в кодировке UTF-8.',
  book_damaged: 'Файл повреждён или имеет неподдерживаемую структуру.',
  book_protected: 'Защищённые файлы не поддерживаются.',
  book_archive: 'EPUB содержит небезопасные пути или превышает лимит распаковки.',
  book_no_text: 'Текстовый слой отсутствует. OCR на этом этапе недоступен.',
  book_storage: 'Не удалось выполнить операцию с хранилищем книги.',
  book_storage_missing: 'Оригинал отсутствует. Проверьте резервную копию. Автоматического восстановления нет.',
  book_storage_denied: 'Нет доступа к оригиналу. Проверьте учётную запись приложения и права хранилища.',
  book_storage_integrity: 'SHA-256 оригинала не совпадает с записью базы.',
  book_reprocess_changed: 'Извлечение изменило бы разделы. Прежний текст и история сохранены.',
  job_interrupted: 'Обработка прервалась. Можно повторить.',
  job_error: 'Обработчик не смог завершить обработку. Можно повторить.',
}
