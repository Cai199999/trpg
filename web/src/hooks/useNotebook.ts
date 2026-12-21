import { useCallback, useEffect, useState } from "react";

export interface NotebookEntry {
  id: string;
  text: string;
  source?: string;
  createdAt: string;
}

export function useNotebook(storageKey: string) {
  const [entries, setEntries] = useState<NotebookEntry[]>([]);

  useEffect(() => {
    if (!storageKey) {
      setEntries([]);
      return;
    }
    try {
      const raw = window.localStorage.getItem(storageKey);
      const parsed = raw ? JSON.parse(raw) : [];
      setEntries(Array.isArray(parsed) ? parsed : []);
    } catch {
      setEntries([]);
    }
  }, [storageKey]);

  const persist = useCallback(
    (next: NotebookEntry[]) => {
      setEntries(next);
      if (!storageKey) return;
      try {
        window.localStorage.setItem(storageKey, JSON.stringify(next));
      } catch {
        /* ignore storage errors */
      }
    },
    [storageKey]
  );

  const add = useCallback(
    (text: string, source = "") => {
      const content = text.trim();
      if (!content) return;
      setEntries((prev) => {
        const next = [
          ...prev,
          {
            id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
            text: content,
            source,
            createdAt: new Date().toISOString(),
          },
        ];
        if (storageKey) {
          try {
            window.localStorage.setItem(storageKey, JSON.stringify(next));
          } catch {
            /* ignore */
          }
        }
        return next;
      });
    },
    [storageKey]
  );

  const remove = useCallback(
    (id: string) => persist(entries.filter((entry) => entry.id !== id)),
    [entries, persist]
  );

  const clear = useCallback(() => persist([]), [persist]);

  return { entries, add, remove, clear };
}
