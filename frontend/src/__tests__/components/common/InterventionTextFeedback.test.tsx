import { fireEvent, render, screen } from '@testing-library/react';
import InterventionTextFeedback from '@/components/common/InterventionTextFeedback';
import { useInterventionTextFeedback } from '@/hooks/useInterventionTextFeedback';

jest.mock('react-i18next', () => jest.requireActual('@/__mocks__/react-i18next'));
jest.mock('@/hooks/useInterventionTextFeedback', () => ({
  useInterventionTextFeedback: jest.fn(),
}));

const mockHook = useInterventionTextFeedback as jest.Mock;

const state = (overrides = {}) => ({ entries: [], loading: false, error: '', ...overrides });

const renderSection = (props = {}) =>
  render(<InterventionTextFeedback interventionId="iv1" title="Your patients" {...props} />);

const trigger = () => screen.getByRole('button', { name: 'Your patients' });
const count = () => screen.getByTestId('text-feedback-count');

describe('InterventionTextFeedback', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('passes the intervention and patient to the hook', () => {
    mockHook.mockReturnValue(state());
    renderSection({ patientId: 'p1' });
    expect(mockHook).toHaveBeenCalledWith('iv1', 'p1');
  });

  it('shows the count in the title and the entries once opened', () => {
    mockHook.mockReturnValue(
      state({
        entries: [
          { text: 'liked it', audio_url: null, date: '2026-12-04T09:00:00Z', source: 'library' },
          { text: 'too long', audio_url: null, date: '2026-12-01T09:00:00Z', source: 'plan' },
        ],
      })
    );
    renderSection();

    expect(count()).toHaveTextContent('2');
    expect(screen.queryByText('liked it')).not.toBeInTheDocument();

    fireEvent.click(trigger());

    expect(screen.getByText('liked it')).toBeInTheDocument();
    expect(screen.getByText('too long')).toBeInTheDocument();
    expect(screen.getAllByText('Library')).toHaveLength(1);
  });

  it('starts closed again for another intervention', () => {
    mockHook.mockReturnValue(
      state({
        entries: [{ text: 'liked it', audio_url: null, date: null, source: 'plan' }],
      })
    );
    const { rerender } = renderSection();
    fireEvent.click(trigger());
    expect(screen.getByText('liked it')).toBeInTheDocument();

    mockHook.mockReturnValue(state());
    rerender(<InterventionTextFeedback interventionId="iv2" title="Your patients" />);

    expect(trigger()).toHaveAttribute('aria-expanded', 'false');
    expect(trigger()).toBeDisabled();
  });

  it('shows an audio player for a voice answer', () => {
    mockHook.mockReturnValue(
      state({
        entries: [{ text: '', audio_url: 'https://x/a.webm', date: null, source: 'plan' }],
      })
    );
    const { container } = renderSection();
    fireEvent.click(trigger());
    expect(container.querySelector('audio')).toHaveAttribute('src', 'https://x/a.webm');
    expect(container.querySelector('audio')).toHaveAttribute('preload', 'none');
  });

  it('cannot be opened while loading or when empty', () => {
    mockHook.mockReturnValue(state({ loading: true }));
    const { rerender } = renderSection();
    expect(trigger()).toBeDisabled();

    mockHook.mockReturnValue(state());
    rerender(<InterventionTextFeedback interventionId="iv1" title="Your patients" />);
    expect(trigger()).toBeDisabled();
    expect(count()).toHaveTextContent('0');
  });

  it('shows the error when loading failed', () => {
    mockHook.mockReturnValue(state({ error: 'Server error' }));
    renderSection();
    expect(count()).toHaveTextContent('–');
    fireEvent.click(trigger());
    expect(screen.getByText('Server error')).toBeInTheDocument();
  });

  it('shows the info bubble only when given', () => {
    mockHook.mockReturnValue(state());
    const { rerender } = renderSection();
    expect(screen.queryByTestId('info-bubble-icon')).not.toBeInTheDocument();
    rerender(<InterventionTextFeedback interventionId="iv1" title="Your patients" info="Note" />);
    const bubble = screen.getByTestId('info-bubble-icon');
    expect(trigger()).not.toContainElement(bubble);
  });
});
