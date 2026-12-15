import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import apiClient from '@/api/client';
import { translateText } from '@/utils/translate';
import { toInterventionView, toLangOpts, type LangOpt } from '@/utils/interventions';
import { asString, isRecord, type UnknownRecord } from '@/utils/typeGuards';

const str = (v: unknown) => asString(v).trim();
const langOf = (item: UnknownRecord | null) => str(item?.language).toLowerCase();
const titleOf = (item: UnknownRecord | null) => str(item?.title) || str(item?.intervention_title);

export type InterventionTranslation = {
  translatedTitle: string;
  /** Set when the shown title differs from the stored one. */
  titleLang: string;
  translatedText: string;
  /** Set when the shown description differs from the stored one. */
  detectedLang: string;
};

const EMPTY: InterventionTranslation = {
  translatedTitle: '',
  titleLang: '',
  translatedText: '',
  detectedLang: '',
};

/** Both texts translated; a failure keeps the stored text. */
const translateBoth = async (
  title: string,
  description: string,
  language: string
): Promise<InterventionTranslation> => {
  const result = { ...EMPTY, translatedTitle: title, translatedText: description };
  try {
    if (description) {
      const r = await translateText(description, language || undefined);
      result.translatedText = r.translatedText;
      result.detectedLang = r.translatedText !== description ? r.detectedSourceLanguage : '';
    }
    if (title) {
      const r = await translateText(title, language || undefined);
      result.translatedTitle = r.translatedText;
      result.titleLang = r.translatedText !== title ? r.detectedSourceLanguage : '';
    }
  } catch {
    // keep the stored text
  }
  return result;
};

/** Translates an intervention's title and description into the app language. */
export const useInterventionTranslation = (
  item: UnknownRecord | null,
  { enabled = true, verbatim = false }: { enabled?: boolean; verbatim?: boolean } = {}
): InterventionTranslation => {
  const hasItem = Boolean(item);
  const title = titleOf(item);
  const description = asString(item?.description);
  const language = asString(item?.language);
  // By text, not object: a rebuilt item with the same text keeps its translation.
  const source = JSON.stringify([language, title, description]);

  // The latest translation and the text it was made from.
  const [done, setDone] = useState<{ source: string; result: InterventionTranslation } | null>(
    null
  );

  useEffect(() => {
    if (!enabled || !hasItem || verbatim) return;
    let alive = true;
    void translateBoth(title, description, language).then((result) => {
      if (alive) setDone({ source, result });
    });
    return () => {
      alive = false;
    };
  }, [enabled, hasItem, verbatim, source, title, description, language]);

  if (!hasItem) return EMPTY;
  // Until this exact text is translated, show it as stored.
  if (verbatim || done?.source !== source) {
    return { ...EMPTY, translatedTitle: title, translatedText: description };
  }
  return done.result;
};

/** Language variants and translation for a detail view; a picked variant is shown as stored. */
export const useInterventionVariant = (item: unknown, show: boolean) => {
  const { i18n } = useTranslation();
  const base = useMemo(() => toInterventionView(item), [item]);

  const [override, setOverride] = useState<UnknownRecord | null>(null);
  const [loadingLangs, setLoadingLangs] = useState(false);
  // guards against a slower, older switch response overwriting a newer one
  const switchRequestIdRef = useRef(0);

  useEffect(() => {
    if (!show) {
      setOverride(null);
      setLoadingLangs(false);
    }
    // invalidates an in-flight switch on close and unmount
    return () => {
      switchRequestIdRef.current += 1;
    };
  }, [show]);

  const current = override || base;
  const currentLang = langOf(current);

  const preferredLang = (i18n?.language || '').slice(0, 2).toLowerCase() || 'en';

  const langOptions: LangOpt[] = useMemo(() => {
    if (!current) return [];
    const opts = [
      ...(currentLang ? [{ language: currentLang, title: titleOf(current) }] : []),
      ...toLangOpts(current.available_languages, titleOf(current)),
    ];
    const seen = new Set<string>();
    const unique = opts
      .map((o) => ({ ...o, language: str(o.language).toLowerCase() }))
      .filter((o) => o.language && !seen.has(o.language) && seen.add(o.language));
    const score = (l: string) => (l === preferredLang ? 0 : l === 'en' ? 1 : l === 'de' ? 2 : 3);
    return unique.sort(
      (a, b) => score(a.language) - score(b.language) || a.language.localeCompare(b.language)
    );
  }, [current, currentLang, preferredLang]);

  const switchLang = useCallback(
    async (lang: string) => {
      const nextLang = str(lang).toLowerCase();
      const externalId = str(current?.external_id);
      if (!externalId || !nextLang || nextLang === currentLang) return;

      const requestId = ++switchRequestIdRef.current;
      setLoadingLangs(true);
      try {
        const res = await apiClient.get('interventions/all/', {
          params: { external_id: externalId, lang: nextLang },
        });
        if (requestId !== switchRequestIdRef.current) return;

        const data = res.data;
        const list = Array.isArray(data)
          ? data
          : isRecord(data) && Array.isArray(data.data)
            ? data.data
            : [];
        if (isRecord(list[0])) setOverride(list[0]);
      } catch {
        // keep the current variant
      } finally {
        if (requestId === switchRequestIdRef.current) setLoadingLangs(false);
      }
    },
    [current, currentLang]
  );

  const translation = useInterventionTranslation(current, {
    enabled: show,
    verbatim: Boolean(override),
  });

  return { current, currentLang, langOptions, loadingLangs, switchLang, ...translation };
};
