"use client";

import { useCallback, useEffect, useRef, useState } from "react";

export type Loaded<T> = {
  data: T | null;
  error: string | null;
  loading: boolean;
  reload: () => Promise<void>;
};

/** Load data once on mount, with loading/error state and a manual reload. */
export function useLoad<T>(load: () => Promise<T>): Loaded<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const loader = useRef(load);

  const fetchNow = useCallback(async () => {
    try {
      const result = await loader.current();
      setData(result);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setLoading(false);
    }
  }, []);

  const reload = useCallback(async () => {
    setLoading(true);
    await fetchNow();
  }, [fetchNow]);

  useEffect(() => {
    void fetchNow();
  }, [fetchNow]);

  return { data, error, loading, reload };
}
