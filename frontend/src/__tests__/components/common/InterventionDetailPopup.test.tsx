import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import InterventionDetailPopup from '@/components/common/InterventionDetailPopup';
import apiClient from '@/api/client';
import { translateText } from '@/utils/translate';

jest.mock('@/api/client', () => ({
  __esModule: true,
  default: { get: jest.fn(), post: jest.fn(), put: jest.fn(), delete: jest.fn() },
}));
jest.mock('react-i18next', () => jest.requireActual('@/__mocks__/react-i18next'));
jest.mock('@/utils/translate', () => ({ translateText: jest.fn() }));
jest.mock('@/components/common/InterventionMediaViewer', () => ({
  __esModule: true,
  default: (props: { media: unknown[] }) => (
    <div data-testid="media-viewer">{props.media.length}</div>
  ),
}));

jest.mock('@/components/common/InterventionTextFeedback', () => ({
  __esModule: true,
  default: (props: { interventionId: string; patientId?: string; title: string }) => (
    <div data-testid="text-feedback">
      {[props.title, props.interventionId, props.patientId ?? '-'].join('|')}
    </div>
  ),
}));

const libraryItem = {
  _id: 'abc123',
  external_id: 'ext-1',
  title: 'Test Intervention',
  description: 'Some useful intervention description',
  content_type: 'Video',
  aims: ['Exercise'],
  tags: ['Balance', 'Home'],
  topic: ['Balance'],
  where: ['Home'],
  provider: 'Pro Senectute',
  duration: 15,
  patient_types: [{ type: 'Orthopedic', diagnosis: 'Knee Injury', frequency: 'Weekly' }],
  preview_img: 'https://example.com/preview.png',
  media: [{ kind: 'external', media_type: 'video', url: 'https://example.com/v.mp4' }],
  language: 'de',
  available_languages: ['de', 'it'],
};

const planEntry = {
  intervention: { ...libraryItem, title: '' },
  intervention_title: 'Plan title',
  description: 'Plan description',
  notes: 'Twice a day',
};

const renderPopup = (props: Partial<React.ComponentProps<typeof InterventionDetailPopup>> = {}) =>
  render(<InterventionDetailPopup show item={libraryItem} handleClose={jest.fn()} {...props} />);

beforeEach(() => {
  jest.clearAllMocks();
  (translateText as jest.Mock).mockImplementation((text: string) =>
    Promise.resolve({ translatedText: `[t] ${text}`, detectedSourceLanguage: 'de' })
  );
});

describe('InterventionDetailPopup', () => {
  it('renders nothing for an item that is not a record', () => {
    const { container } = renderPopup({ item: null });
    expect(container).toBeEmptyDOMElement();
  });

  it('shows the translated title and description, with the original in a tooltip', async () => {
    renderPopup();
    expect(await screen.findByText('[t] Test Intervention')).toBeInTheDocument();
    expect(screen.getByText('[t] Some useful intervention description')).toBeInTheDocument();
    expect(translateText).toHaveBeenCalledWith('Test Intervention', 'de');
  });

  it('shows the stored text when translation fails', async () => {
    (translateText as jest.Mock).mockRejectedValue(new Error('down'));
    renderPopup();
    expect(await screen.findByText('Test Intervention')).toBeInTheDocument();
    expect(screen.getByText('Some useful intervention description')).toBeInTheDocument();
  });

  it('reads a plan entry with a nested intervention and intervention_title', async () => {
    renderPopup({ item: planEntry });
    expect(await screen.findByText('[t] Plan title')).toBeInTheDocument();
    expect(screen.getByText('[t] Plan description')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'IT' })).toBeInTheDocument();
    expect(screen.getByTestId('media-viewer')).toHaveTextContent('1');
  });

  it('shows the aim in the badge row and the tags under their own heading', async () => {
    renderPopup();
    const tags = await screen.findByLabelText('Tags');
    expect(
      within(tags)
        .getAllByText(/./)
        .map((el) => el.textContent)
    ).toEqual(['Balance', 'Home']);
    expect(screen.getByText('Tags')).toBeInTheDocument();
    expect(within(tags).queryByText('Exercise')).not.toBeInTheDocument();
    expect(screen.getByText('Exercise')).toBeInTheDocument();
  });

  it('shows the medium as in the list, then provider and duration, but no language badge', async () => {
    renderPopup();
    expect((await screen.findByText('Media type:')).parentElement).toHaveTextContent(
      'Media type: Video'
    );
    expect(screen.queryByText('DE', { selector: 'div' })).not.toBeInTheDocument();
    expect(screen.getByText('Provider: Pro Senectute')).toBeInTheDocument();
    expect(screen.getByText('Duration:').parentElement).toHaveTextContent('Duration: 15 min');
    expect(screen.getByText('ID: ext-1')).toBeInTheDocument();
  });

  it('shows "Recommended for" and the preview image', async () => {
    renderPopup();
    expect(await screen.findByText('Recommended for')).toBeInTheDocument();
    expect(screen.getByText('Orthopedic • Knee Injury • Weekly')).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'Preview' })).toHaveAttribute(
      'src',
      'https://example.com/preview.png'
    );
  });

  it('skips an empty diagnosis in a "Recommended for" badge', async () => {
    renderPopup({
      item: {
        ...libraryItem,
        patient_types: [{ type: 'Orthopedic', diagnosis: '', frequency: 'Weekly' }],
      },
    });
    expect(await screen.findByText('Orthopedic • Weekly')).toBeInTheDocument();
  });

  it('shows the lock icon and no "Recommended for" for a private intervention', async () => {
    renderPopup({ item: { ...libraryItem, is_private: true } });
    await screen.findByText('[t] Test Intervention');
    expect(screen.getByRole('heading', { level: 2 }).querySelector('svg')).toBeInTheDocument();
    expect(screen.queryByText('Recommended for')).not.toBeInTheDocument();
  });

  it('leaves out optional parts the item does not have', async () => {
    renderPopup({
      item: { title: 'Bare', description: 'Only text', language: 'de' },
    });
    await screen.findByText('[t] Bare');
    expect(screen.queryByLabelText('Tags')).not.toBeInTheDocument();
    expect(screen.queryByText('Recommended for')).not.toBeInTheDocument();
    expect(screen.queryByRole('img', { name: 'Preview' })).not.toBeInTheDocument();
    expect(screen.queryByText('Media type:')).not.toBeInTheDocument();
    expect(screen.queryByText(/^ID:/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Original language/)).not.toBeInTheDocument();
  });

  it('shows levels and sex only when they narrow who the intervention suits', async () => {
    renderPopup({
      item: {
        ...libraryItem,
        cognitive_level: 'easy',
        physical_level: 'For all levels',
        sex_specific: 'female',
      },
    });
    await screen.findByText('[t] Test Intervention');
    expect(screen.getByText('Cognitive level: easy')).toBeInTheDocument();
    expect(screen.getByText('Sex specific: female')).toBeInTheDocument();
    expect(screen.queryByText(/Physical level/)).not.toBeInTheDocument();
  });

  it('hides "for all levels" and "unisex"', async () => {
    renderPopup({
      item: {
        ...libraryItem,
        cognitive_level: 'for all levels',
        physical_level: '',
        sex_specific: 'unisex',
      },
    });
    await screen.findByText('[t] Test Intervention');
    expect(
      screen.queryByText(/Cognitive level|Physical level|Sex specific/)
    ).not.toBeInTheDocument();
  });

  it('shows the original language under the language buttons', async () => {
    renderPopup({ item: { ...libraryItem, original_language: 'it' } });
    expect(await screen.findByText('Original language: IT')).toBeInTheDocument();
  });

  it('shows the original language even without language buttons', async () => {
    renderPopup({ item: { title: 'Bare', description: 'Only text', original_language: 'de' } });
    await screen.findByText('[t] Bare');
    expect(screen.queryByText('Languages')).not.toBeInTheDocument();
    const line = screen.getByText('Original language: DE');
    expect(line).not.toHaveClass('-mt-2');
  });

  it('leaves out a link-only media item without an http(s) link', async () => {
    renderPopup({
      item: {
        ...libraryItem,
        media: [
          { kind: 'file', media_type: 'website', file_path: 'uploads/p.html', title: 'Local' },
        ],
      },
    });
    expect(await screen.findByTestId('media-viewer')).toHaveTextContent('0');
  });

  it('reads the detail fields from a plan entry', async () => {
    renderPopup({
      item: { ...planEntry, intervention: { ...planEntry.intervention, physical_level: 'high' } },
    });
    expect(await screen.findByText('Physical level: high')).toBeInTheDocument();
  });

  it('shows the language row even with a single language', async () => {
    renderPopup({ item: { title: 'Bare', description: 'Only text', language: 'de' } });
    await screen.findByText('[t] Bare');
    expect(screen.getByText('Languages')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'DE' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('shows no language row for an item without a language', async () => {
    renderPopup({ item: { title: 'No language', description: 'Text' } });
    await screen.findByText('[t] No language');
    expect(screen.queryByText('Languages')).not.toBeInTheDocument();
  });

  it('shows the all-patients rating', async () => {
    renderPopup({ item: { ...libraryItem, avg_rating: 4.5, rating_count: 6 } });
    const summary = await screen.findByTestId('rating-summary');
    expect(summary).toHaveTextContent('4.5');
    expect(summary).toHaveTextContent('(6)');
    expect(summary).not.toHaveTextContent('This patient');
  });

  it("adds the patient's own rating when given", async () => {
    renderPopup({
      item: { ...planEntry, avg_rating: 4.2, rating_count: 10 },
      patientRating: { _id: 'x', external_id: '', averageRating: 3, ratingCount: 2 },
    });
    expect(await screen.findByTestId('rating-summary')).toHaveTextContent('This patient 3.0 (2)');
  });

  it('shows no rating line when nobody has rated the intervention', async () => {
    renderPopup();
    await screen.findByText('[t] Test Intervention');
    expect(screen.queryByTestId('rating-summary')).not.toBeInTheDocument();
  });

  it('shows a picked language variant as stored and keeps the rating from the prop', async () => {
    (apiClient.get as jest.Mock).mockResolvedValue({
      data: [{ ...libraryItem, language: 'it', title: 'Titolo', description: 'Descrizione' }],
    });
    renderPopup({ item: { ...libraryItem, avg_rating: 4.5, rating_count: 6 } });
    await screen.findByText('[t] Test Intervention');

    fireEvent.click(screen.getByRole('button', { name: 'IT' }));

    expect(await screen.findByText('Titolo')).toBeInTheDocument();
    expect(screen.getByText('Descrizione')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'IT' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('rating-summary')).toHaveTextContent('4.5');
  });

  it('closes on Escape and from the dialog close button', async () => {
    const handleClose = jest.fn();
    renderPopup({ handleClose });
    await screen.findByText('[t] Test Intervention');

    fireEvent.keyDown(document, { key: 'Escape', code: 'Escape' });
    expect(handleClose).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: /close/i }));
    await waitFor(() => expect(handleClose).toHaveBeenCalledTimes(2));
  });

  describe('text feedback', () => {
    it("shows only the therapist's patients' feedback without a patient", () => {
      renderPopup();
      expect(screen.getAllByTestId('text-feedback').map((el) => el.textContent)).toEqual([
        'Your patients|abc123|-',
      ]);
    });

    it("adds the patient's own feedback first when a patient is in context", () => {
      renderPopup({ patientId: 'p1' });
      expect(screen.getAllByTestId('text-feedback').map((el) => el.textContent)).toEqual([
        'This patient|abc123|p1',
        'Your patients|abc123|-',
      ]);
    });
  });
});
