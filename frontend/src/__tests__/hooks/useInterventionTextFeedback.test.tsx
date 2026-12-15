import { act, renderHook, waitFor } from '@testing-library/react';
import apiClient from '@/api/client';
import { useInterventionTextFeedback } from '@/hooks/useInterventionTextFeedback';

jest.mock('@/api/client', () => jest.requireActual('@/__mocks__/api/client'));
jest.mock('react-i18next', () => jest.requireActual('@/__mocks__/react-i18next'));

const entry = {
  text: 'too long',
  audio_url: null,
  date: '2026-12-01T09:00:00+00:00',
  source: 'plan',
};

describe('useInterventionTextFeedback', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it("loads the caller's patients' feedback without a patient", async () => {
    (apiClient.get as jest.Mock).mockResolvedValueOnce({ data: { feedback: [entry] } });

    const { result } = renderHook(() => useInterventionTextFeedback('iv1'));

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(apiClient.get).toHaveBeenCalledWith('/interventions/iv1/text-feedback/', {
      params: undefined,
    });
    expect(result.current.entries).toEqual([entry]);
  });

  it("loads one patient's feedback with a patient", async () => {
    (apiClient.get as jest.Mock).mockResolvedValueOnce({ data: { feedback: [] } });

    const { result } = renderHook(() => useInterventionTextFeedback('iv1', 'p1'));

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(apiClient.get).toHaveBeenCalledWith('/interventions/iv1/text-feedback/', {
      params: { patient_id: 'p1' },
    });
  });

  it('normalizes entries and treats an unexpected shape as none', async () => {
    (apiClient.get as jest.Mock).mockResolvedValueOnce({
      data: { feedback: [{ text: 'x', source: 'odd' }, 'junk', { text: 'y', source: 'library' }] },
    });

    const { result } = renderHook(() => useInterventionTextFeedback('iv1'));

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.entries).toEqual([
      { text: 'x', audio_url: null, date: null, source: 'plan' },
      { text: 'y', audio_url: null, date: null, source: 'library' },
    ]);

    (apiClient.get as jest.Mock).mockResolvedValueOnce({ data: {} });
    const other = renderHook(() => useInterventionTextFeedback('iv2'));
    await waitFor(() => expect(other.result.current.loading).toBe(false));
    expect(other.result.current.entries).toEqual([]);
  });

  it('sets an error when loading fails', async () => {
    (apiClient.get as jest.Mock).mockRejectedValueOnce({
      response: { data: { message: 'Server error' } },
    });

    const { result } = renderHook(() => useInterventionTextFeedback('iv1'));

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.error).toBe('Server error');
    expect(result.current.entries).toEqual([]);
  });

  it('does not call the API without an intervention', () => {
    const { result } = renderHook(() => useInterventionTextFeedback(''));

    expect(apiClient.get).not.toHaveBeenCalled();
    expect(result.current.loading).toBe(false);
  });

  it('clears the previous entries while another intervention loads', async () => {
    (apiClient.get as jest.Mock).mockResolvedValueOnce({ data: { feedback: [entry] } });
    const { result, rerender } = renderHook(({ id }) => useInterventionTextFeedback(id), {
      initialProps: { id: 'iv1' },
    });
    await waitFor(() => expect(result.current.entries).toEqual([entry]));

    (apiClient.get as jest.Mock).mockReturnValueOnce(new Promise(() => {}));
    rerender({ id: 'iv2' });

    expect(result.current.loading).toBe(true);
    expect(result.current.entries).toEqual([]);
  });

  it('clears a previous error when the intervention goes away', async () => {
    (apiClient.get as jest.Mock).mockRejectedValueOnce({
      response: { data: { message: 'Server error' } },
    });
    const { result, rerender } = renderHook(({ id }) => useInterventionTextFeedback(id), {
      initialProps: { id: 'iv1' },
    });
    await waitFor(() => expect(result.current.error).toBe('Server error'));

    rerender({ id: '' });

    expect(result.current.error).toBe('');
    expect(result.current.loading).toBe(false);
  });

  it('ignores a response that arrives after unmount', async () => {
    let resolveGet!: (value: unknown) => void;
    (apiClient.get as jest.Mock).mockReturnValueOnce(
      new Promise((resolve) => {
        resolveGet = resolve;
      })
    );
    const { result, unmount } = renderHook(() => useInterventionTextFeedback('iv1'));

    unmount();
    await act(async () => resolveGet({ data: { feedback: [entry] } }));

    expect(result.current.entries).toEqual([]);
  });
});
