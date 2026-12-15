import { act, renderHook, waitFor } from '@testing-library/react';
import apiClient from '@/api/client';
import { translateText } from '@/utils/translate';
import { useInterventionTranslation, useInterventionVariant } from '@/hooks/useInterventionVariant';

jest.mock('@/api/client', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn(), put: jest.fn(), delete: jest.fn() },
}));
jest.mock('react-i18next', () => jest.requireActual('@/__mocks__/react-i18next'));
jest.mock('@/utils/translate', () => ({ translateText: jest.fn() }));

const translated = (text: string) =>
  Promise.resolve({ translatedText: `[t] ${text}`, detectedSourceLanguage: 'de' });

const item = {
  _id: 'i1',
  external_id: 'ext-1',
  title: 'Titel',
  description: 'Beschreibung',
  language: 'de',
  available_languages: ['de', 'it', 'FR', 'en'],
};

const planEntry = { intervention: item, intervention_title: 'Plan title' };
const noExternalId = { ...item, external_id: '' };

const deferred = () => {
  let resolve!: (v: unknown) => void;
  const promise = new Promise((res) => {
    resolve = res;
  });
  return { promise, resolve };
};

beforeEach(() => {
  jest.clearAllMocks();
  (translateText as jest.Mock).mockImplementation(translated);
  (apiClient.get as jest.Mock).mockResolvedValue({ data: [] });
});

describe('useInterventionTranslation', () => {
  it('translates title and description from the stored language', async () => {
    const { result } = renderHook(() => useInterventionTranslation(item));

    await waitFor(() => expect(result.current.translatedTitle).toBe('[t] Titel'));
    expect(result.current).toEqual({
      translatedTitle: '[t] Titel',
      titleLang: 'de',
      translatedText: '[t] Beschreibung',
      detectedLang: 'de',
    });
    expect(translateText).toHaveBeenCalledWith('Titel', 'de');
  });

  it("drops the previous item's translation while the next one loads", async () => {
    const other = { ...item, _id: 'i2', title: 'Anderer', description: 'Andere' };
    const { result, rerender } = renderHook(({ rec }) => useInterventionTranslation(rec), {
      initialProps: { rec: item },
    });
    await waitFor(() => expect(result.current.translatedTitle).toBe('[t] Titel'));

    const pending = deferred();
    (translateText as jest.Mock).mockImplementation(() => pending.promise);
    rerender({ rec: other });

    expect(result.current).toEqual({
      translatedTitle: 'Anderer',
      titleLang: '',
      translatedText: 'Andere',
      detectedLang: '',
    });
    await act(async () => pending.resolve({ translatedText: 'x', detectedSourceLanguage: 'de' }));
  });

  it("never renders the previous item's translation for the next item", async () => {
    const other = { ...item, _id: 'i2', title: 'Anderer', description: 'Andere' };
    const seen: Array<{ title: string; shown: string }> = [];
    const { result, rerender } = renderHook(
      ({ rec }: { rec: typeof item }) => {
        const r = useInterventionTranslation(rec);
        seen.push({ title: rec.title, shown: r.translatedTitle });
        return r;
      },
      { initialProps: { rec: item } }
    );
    await waitFor(() => expect(result.current.translatedTitle).toBe('[t] Titel'));

    rerender({ rec: other });
    await waitFor(() => expect(result.current.translatedTitle).toBe('[t] Anderer'));
    expect(seen.filter((s) => s.title === 'Anderer').map((s) => s.shown)).not.toContain(
      '[t] Titel'
    );
  });

  it('keeps the translation when the item is rebuilt with the same text', async () => {
    const { result, rerender } = renderHook(
      ({ rec }: { rec: Record<string, unknown> }) => useInterventionTranslation(rec),
      { initialProps: { rec: item } }
    );
    await waitFor(() => expect(result.current.translatedTitle).toBe('[t] Titel'));
    (translateText as jest.Mock).mockClear();

    rerender({ rec: { ...item, completed: true } });

    expect(result.current.translatedTitle).toBe('[t] Titel');
    expect(result.current.translatedText).toBe('[t] Beschreibung');
    expect(translateText).not.toHaveBeenCalled();
  });

  it('falls back to intervention_title', async () => {
    const planOnly = { intervention_title: 'Plan', language: 'de' };
    const { result } = renderHook(() => useInterventionTranslation(planOnly));
    await waitFor(() => expect(result.current.translatedTitle).toBe('[t] Plan'));
  });

  it('leaves the flags empty when translation returns the same text', async () => {
    (translateText as jest.Mock).mockImplementation((text: string) =>
      Promise.resolve({ translatedText: text, detectedSourceLanguage: 'en' })
    );
    const { result } = renderHook(() => useInterventionTranslation(item));
    await waitFor(() => expect(result.current.translatedTitle).toBe('Titel'));
    expect(result.current.titleLang).toBe('');
    expect(result.current.detectedLang).toBe('');
  });

  it('shows the stored text when translation fails', async () => {
    (translateText as jest.Mock).mockRejectedValue(new Error('down'));
    const { result } = renderHook(() => useInterventionTranslation(item));
    await waitFor(() => expect(result.current.translatedTitle).toBe('Titel'));
    expect(result.current.translatedText).toBe('Beschreibung');
    expect(result.current.titleLang).toBe('');
  });

  it('shows the stored text without translating when verbatim', async () => {
    const { result } = renderHook(() => useInterventionTranslation(item, { verbatim: true }));
    await waitFor(() => expect(result.current.translatedTitle).toBe('Titel'));
    expect(translateText).not.toHaveBeenCalled();
  });

  it('does nothing while disabled, and skips empty texts', async () => {
    renderHook(() => useInterventionTranslation(item, { enabled: false }));
    const titleOnly = { title: 'Only title', language: 'de' };
    renderHook(() => useInterventionTranslation(titleOnly));
    await waitFor(() => expect(translateText).toHaveBeenCalledTimes(1));
    expect(translateText).toHaveBeenCalledWith('Only title', 'de');
  });

  it('returns empty values for no item', () => {
    const { result } = renderHook(() => useInterventionTranslation(null));
    expect(result.current.translatedTitle).toBe('');
  });
});

describe('useInterventionVariant', () => {
  it('flattens a plan entry', async () => {
    const { result } = renderHook(() => useInterventionVariant(planEntry, true));
    expect(result.current.current).toMatchObject({ title: 'Plan title', external_id: 'ext-1' });
    expect(result.current.currentLang).toBe('de');
    await waitFor(() => expect(result.current.translatedTitle).toBe('[t] Plan title'));
  });

  it('lists each language once, app language (en) first, then de, then alphabetically', async () => {
    const { result } = renderHook(() => useInterventionVariant(item, true));
    expect(result.current.langOptions.map((o) => o.language)).toEqual(['en', 'de', 'fr', 'it']);
    await waitFor(() => expect(result.current.translatedTitle).toBe('[t] Titel'));
  });

  it('loads the picked variant by external_id and shows it as stored', async () => {
    (apiClient.get as jest.Mock).mockResolvedValue({
      data: [{ ...item, language: 'it', title: 'Titolo', description: 'Descrizione' }],
    });
    const { result } = renderHook(() => useInterventionVariant(item, true));
    await waitFor(() => expect(result.current.translatedTitle).toBe('[t] Titel'));
    (translateText as jest.Mock).mockClear();

    await act(() => result.current.switchLang('it'));

    expect(apiClient.get).toHaveBeenCalledWith('interventions/all/', {
      params: { external_id: 'ext-1', lang: 'it' },
    });
    await waitFor(() => expect(result.current.translatedTitle).toBe('Titolo'));
    expect(result.current.currentLang).toBe('it');
    expect(result.current.translatedText).toBe('Descrizione');
    expect(translateText).not.toHaveBeenCalled();
  });

  it("never renders the previous language's translation after a switch", async () => {
    (apiClient.get as jest.Mock).mockResolvedValue({
      data: [{ ...item, language: 'it', title: 'Titolo', description: 'Descrizione' }],
    });
    const seen: Array<{ lang: string; shown: string }> = [];
    const { result } = renderHook(() => {
      const r = useInterventionVariant(item, true);
      seen.push({ lang: r.currentLang, shown: r.translatedTitle });
      return r;
    });
    await waitFor(() => expect(result.current.translatedTitle).toBe('[t] Titel'));

    await act(() => result.current.switchLang('it'));

    expect(seen.filter((s) => s.lang === 'it').map((s) => s.shown)).not.toContain('[t] Titel');
  });

  it('accepts a { data: [...] } response', async () => {
    (apiClient.get as jest.Mock).mockResolvedValue({
      data: { data: [{ ...item, language: 'it' }] },
    });
    const { result } = renderHook(() => useInterventionVariant(item, true));
    await act(() => result.current.switchLang('it'));
    expect(result.current.currentLang).toBe('it');
  });

  it('does not call the API for the current language or without an external_id', async () => {
    const { result } = renderHook(() => useInterventionVariant(item, true));
    await act(() => result.current.switchLang('DE'));
    const noExt = renderHook(() => useInterventionVariant(noExternalId, true));
    await act(() => noExt.result.current.switchLang('it'));
    expect(apiClient.get).not.toHaveBeenCalled();
  });

  it('keeps the current variant when the request fails', async () => {
    (apiClient.get as jest.Mock).mockRejectedValue(new Error('down'));
    const { result } = renderHook(() => useInterventionVariant(item, true));
    await act(() => result.current.switchLang('it'));
    expect(result.current.currentLang).toBe('de');
    expect(result.current.loadingLangs).toBe(false);
  });

  it('ignores an older switch that resolves after a newer one', async () => {
    const itReq = deferred();
    const fr = deferred();
    (apiClient.get as jest.Mock).mockImplementation((_url: string, cfg: any) =>
      cfg.params.lang === 'it' ? itReq.promise : fr.promise
    );
    const { result } = renderHook(() => useInterventionVariant(item, true));

    act(() => {
      void result.current.switchLang('it');
    });
    act(() => {
      void result.current.switchLang('fr');
    });
    await act(async () => {
      fr.resolve({ data: [{ ...item, language: 'fr' }] });
      await fr.promise;
    });
    await act(async () => {
      itReq.resolve({ data: [{ ...item, language: 'it' }] });
      await itReq.promise;
    });

    expect(result.current.currentLang).toBe('fr');
    expect(result.current.loadingLangs).toBe(false);
  });

  it('drops a switch that resolves after closing, and resets the variant on close', async () => {
    const itReq = deferred();
    (apiClient.get as jest.Mock).mockReturnValue(itReq.promise);
    const { result, rerender } = renderHook(({ show }) => useInterventionVariant(item, show), {
      initialProps: { show: true },
    });

    act(() => {
      void result.current.switchLang('it');
    });
    rerender({ show: false });
    await act(async () => {
      itReq.resolve({ data: [{ ...item, language: 'it' }] });
      await itReq.promise;
    });
    rerender({ show: true });

    expect(result.current.currentLang).toBe('de');
    await waitFor(() => expect(result.current.translatedTitle).toBe('[t] Titel'));
  });

  it('returns no item and no languages for a non-record', () => {
    const { result } = renderHook(() => useInterventionVariant(null, true));
    expect(result.current.current).toBeNull();
    expect(result.current.langOptions).toEqual([]);
  });
});
