import { useCallback, useEffect, useState } from "react";
import i18n from "../i18n";
import { api, ApiError } from "./api";
import { errorText } from "./errors";

export interface FetchState<T> {
  data: T | null;
  /** A sentence for people (translated for network, rate-limit and server failures). */
  error: string | null;
  /** HTTP status of the last failure (0 when the network failed), so pages can tell "not built yet" (503) from other errors. */
  status: number | null;
  loading: boolean;
  reload: () => void;
}

interface State<T> { data: T | null; error: string | null; status: number | null; loading: boolean }

export function useFetch<T>(path: string | null): FetchState<T> {
  const [state, setState] = useState<State<T>>({ data: null, error: null, status: null, loading: !!path });
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!path) return;
    let live = true;
    setState((s) => ({ ...s, loading: true, error: null, status: null }));
    api<T>(path)
      .then((data) => live && setState({ data, error: null, status: null, loading: false }))
      .catch((e: unknown) => live && setState({ data: null, error: errorText(e, i18n.t), status: e instanceof ApiError ? e.status : 0, loading: false }));
    return () => {
      live = false;
    };
  }, [path, tick]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { ...state, reload };
}
