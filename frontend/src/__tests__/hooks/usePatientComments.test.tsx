import { act, renderHook, waitFor } from '@testing-library/react';
import apiClient from '@/api/client';
import { usePatientComments } from '@/hooks/usePatientComments';
import commentsSeenStore from '@/stores/commentsSeenStore';

jest.mock('@/api/client', () => jest.requireActual('@/__mocks__/api/client'));
jest.mock('react-i18next', () => jest.requireActual('@/__mocks__/react-i18next'));
jest.mock('@/stores/commentsSeenStore', () => ({
  __esModule: true,
  default: { markSeen: jest.fn() },
}));

const newest = { text: 'new', created_at: '2026-01-02T00:00:00+00:00', commented_by: 'A' };
const older = { text: 'old', created_at: '2026-01-01T00:00:00+00:00', commented_by: 'B' };

describe('usePatientComments', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('loads the comments, marks the newest seen and reports the list', async () => {
    (apiClient.get as jest.Mock).mockResolvedValueOnce({ data: { comments: [newest, older] } });
    const onChange = jest.fn();

    const { result } = renderHook(() => usePatientComments('p1', onChange));

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(apiClient.get).toHaveBeenCalledWith('/patients/p1/comments/');
    expect(result.current.comments).toEqual([newest, older]);
    expect(commentsSeenStore.markSeen).toHaveBeenCalledWith('p1', newest.created_at);
    expect(onChange).toHaveBeenCalledWith([newest, older]);
  });

  it('marks nothing seen when closed before the comments arrive', async () => {
    let resolveGet!: (value: unknown) => void;
    (apiClient.get as jest.Mock).mockReturnValueOnce(
      new Promise((resolve) => {
        resolveGet = resolve;
      })
    );
    const onChange = jest.fn();
    const { unmount } = renderHook(() => usePatientComments('p1', onChange));

    unmount();
    await act(async () => resolveGet({ data: { comments: [newest] } }));

    expect(commentsSeenStore.markSeen).not.toHaveBeenCalled();
    expect(onChange).not.toHaveBeenCalled();
  });

  it('treats an unexpected response shape as no comments', async () => {
    (apiClient.get as jest.Mock).mockResolvedValueOnce({ data: {} });

    const { result } = renderHook(() => usePatientComments('p1'));

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.comments).toEqual([]);
  });

  it('sets an error when loading fails', async () => {
    (apiClient.get as jest.Mock).mockRejectedValueOnce({
      response: { data: { message: 'Server error' } },
    });

    const { result } = renderHook(() => usePatientComments('p1'));

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.error).toBe('Server error');
  });

  it('does not refetch when the caller passes a new onChange each render', async () => {
    (apiClient.get as jest.Mock).mockResolvedValue({ data: { comments: [] } });

    const { result, rerender } = renderHook(() => usePatientComments('p1', () => {}));
    await waitFor(() => expect(result.current.loading).toBe(false));
    rerender();

    expect(apiClient.get).toHaveBeenCalledTimes(1);
  });

  it('posts the trimmed draft, applies the returned list and clears the draft', async () => {
    (apiClient.get as jest.Mock).mockResolvedValueOnce({ data: { comments: [older] } });
    (apiClient.post as jest.Mock).mockResolvedValueOnce({ data: { comments: [newest, older] } });
    const onChange = jest.fn();
    const { result } = renderHook(() => usePatientComments('p1', onChange));
    await waitFor(() => expect(result.current.loading).toBe(false));

    act(() => result.current.setDraft('  new  '));
    await act(() => result.current.addComment());

    expect(apiClient.post).toHaveBeenCalledWith('/patients/p1/comments/', { text: 'new' });
    expect(result.current.comments).toEqual([newest, older]);
    expect(result.current.draft).toBe('');
    expect(result.current.submitting).toBe(false);
    expect(commentsSeenStore.markSeen).toHaveBeenLastCalledWith('p1', newest.created_at);
    expect(onChange).toHaveBeenLastCalledWith([newest, older]);
  });

  it('does not post a whitespace-only draft', async () => {
    (apiClient.get as jest.Mock).mockResolvedValueOnce({ data: { comments: [] } });
    const { result } = renderHook(() => usePatientComments('p1'));
    await waitFor(() => expect(result.current.loading).toBe(false));

    act(() => result.current.setDraft('   '));
    await act(() => result.current.addComment());

    expect(apiClient.post).not.toHaveBeenCalled();
  });

  it('keeps the list and the draft when posting fails', async () => {
    (apiClient.get as jest.Mock).mockResolvedValueOnce({ data: { comments: [older] } });
    (apiClient.post as jest.Mock).mockRejectedValueOnce({
      response: { data: { message: 'Text too long' } },
    });
    const { result } = renderHook(() => usePatientComments('p1'));
    await waitFor(() => expect(result.current.loading).toBe(false));

    act(() => result.current.setDraft('hello'));
    await act(() => result.current.addComment());

    expect(result.current.error).toBe('Text too long');
    expect(result.current.comments).toEqual([older]);
    expect(result.current.draft).toBe('hello');
    expect(result.current.submitting).toBe(false);
  });
});
