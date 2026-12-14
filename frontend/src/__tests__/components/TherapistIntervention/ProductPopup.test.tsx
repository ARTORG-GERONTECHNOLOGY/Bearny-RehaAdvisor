import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import ProductPopup from '@/components/TherapistInterventionPage/ProductPopup';

jest.mock('react-i18next', () => jest.requireActual('@/__mocks__/react-i18next'));

// Mock apiClient to avoid import.meta errors
jest.mock('@/api/client', () => ({
  __esModule: true,
  default: {
    get: jest.fn(),
    post: jest.fn(),
    put: jest.fn(),
    delete: jest.fn(),
  },
}));

jest.mock('@/utils/translate', () => ({
  translateText: jest.fn((text: string) =>
    Promise.resolve({ translatedText: `[translated] ${text}`, detectedSourceLanguage: 'de' })
  ),
}));

jest.mock('@microlink/react', () => (props: any) => <div data-testid="microlink">{props.url}</div>);

jest.mock('@/components/common/PlayableMedia', () => ({
  PlayableMedia: (props: any) => <div data-testid="playable-media">{props.label}</div>,
}));

const mockItem = {
  _id: 'abc123',
  external_id: 'ext-1',
  title: 'Test Intervention',
  description: 'Some useful intervention description',
  content_type: 'video',
  benefitFor: ['mobility'],
  tags: ['rehab', 'exercise'],
  patient_types: [{ type: 'Orthopedic', diagnosis: 'Knee Injury', frequency: 'Weekly' }],
  media_file: null,
  media_url: null,
  link: null,
  language: 'de',
  available_languages: ['de', 'it', 'fr'],
};

const tagColors = {
  rehab: '#3498db',
  exercise: '#e74c3c',
};

describe('ProductPopup rating', () => {
  it('shows the all-patients rating', () => {
    render(
      <ProductPopup
        show={true}
        item={{ ...mockItem, avg_rating: 4.5, rating_count: 6 }}
        handleClose={() => {}}
        tagColors={tagColors}
      />
    );
    const summary = screen.getByTestId('rating-summary');
    expect(summary).toHaveTextContent('4.5');
    expect(summary).toHaveTextContent('(6)');
  });

  it('shows no rating line when nobody has rated the intervention', () => {
    render(
      <ProductPopup show={true} item={mockItem} handleClose={() => {}} tagColors={tagColors} />
    );
    expect(screen.queryByTestId('rating-summary')).not.toBeInTheDocument();
  });
});

describe('ProductPopup language toggle', () => {
  it('shows the picked variant as-is instead of re-translating it to the app language', async () => {
    const { translateText } = jest.requireMock('@/utils/translate');
    const apiClient = jest.requireMock('@/api/client').default;

    apiClient.get.mockImplementation((url: string, config: { params?: { lang?: string } }) => {
      if (url === 'interventions/all/' && config?.params?.lang === 'it') {
        return Promise.resolve({
          data: [
            {
              ...mockItem,
              language: 'it',
              title: 'Titolo italiano',
              description: 'Descrizione italiana',
            },
          ],
        });
      }
      return Promise.resolve({ data: [] });
    });

    render(
      <ProductPopup show={true} item={mockItem} handleClose={() => {}} tagColors={tagColors} />
    );

    // Initial variant is translated to the app language (default behavior).
    await waitFor(() =>
      expect(screen.getByText('[translated] Test Intervention')).toBeInTheDocument()
    );

    fireEvent.click(screen.getByRole('button', { name: 'IT' }));

    // The Italian variant should be shown verbatim, not re-translated back
    // to the therapist's app language (which would make every language look identical).
    await waitFor(() => expect(screen.getByText('Titolo italiano')).toBeInTheDocument());
    expect(screen.getByText('Descrizione italiana')).toBeInTheDocument();
    expect(screen.queryByText(/\[translated\] Titolo italiano/)).not.toBeInTheDocument();

    const translateCallsAfterSwitch = translateText.mock.calls.length;
    expect(translateText.mock.calls.some(([text]: [string]) => text === 'Titolo italiano')).toBe(
      false
    );
    expect(translateCallsAfterSwitch).toBeGreaterThan(0);
  });

  it('ignores a stale switch response when a newer switch was triggered first', async () => {
    const apiClient = jest.requireMock('@/api/client').default;

    let resolveIt: (v: unknown) => void = () => {};
    let resolveFr: (v: unknown) => void = () => {};
    const itPromise = new Promise((res) => {
      resolveIt = res;
    });
    const frPromise = new Promise((res) => {
      resolveFr = res;
    });

    apiClient.get.mockImplementation((url: string, config: { params?: { lang?: string } }) => {
      if (config?.params?.lang === 'it') return itPromise;
      if (config?.params?.lang === 'fr') return frPromise;
      return Promise.resolve({ data: [] });
    });

    render(
      <ProductPopup show={true} item={mockItem} handleClose={() => {}} tagColors={tagColors} />
    );

    // click IT, then FR before IT's (slower) request resolves
    fireEvent.click(screen.getByRole('button', { name: 'IT' }));
    fireEvent.click(screen.getByRole('button', { name: 'FR' }));

    // FR (the newer click) resolves first
    resolveFr({ data: [{ ...mockItem, language: 'fr', title: 'Titre français' }] });
    await waitFor(() => expect(screen.getByText('Titre français')).toBeInTheDocument());

    // IT (the stale, older click) resolves after — it must not overwrite FR.
    await act(async () => {
      resolveIt({ data: [{ ...mockItem, language: 'it', title: 'Titolo italiano' }] });
      await itPromise;
    });

    expect(screen.getByText('Titre français')).toBeInTheDocument();
    expect(screen.queryByText('Titolo italiano')).not.toBeInTheDocument();
  });

  it('ignores a language switch response that resolves after the popup was closed', async () => {
    const apiClient = jest.requireMock('@/api/client').default;

    let resolveIt: (v: unknown) => void = () => {};
    const itPromise = new Promise((res) => {
      resolveIt = res;
    });
    apiClient.get.mockImplementation((url: string, config: { params?: { lang?: string } }) => {
      if (config?.params?.lang === 'it') return itPromise;
      return Promise.resolve({ data: [] });
    });

    const { rerender } = render(
      <ProductPopup show={true} item={mockItem} handleClose={() => {}} tagColors={tagColors} />
    );

    fireEvent.click(screen.getByRole('button', { name: 'IT' }));

    // close while the switch request is still in flight
    rerender(
      <ProductPopup show={false} item={mockItem} handleClose={() => {}} tagColors={tagColors} />
    );

    // the stale request resolves while the popup is closed
    await act(async () => {
      resolveIt({ data: [{ ...mockItem, language: 'it', title: 'Titolo italiano' }] });
      await itPromise;
    });

    // reopen — should show the original item translated, not the stale IT variant
    rerender(
      <ProductPopup show={true} item={mockItem} handleClose={() => {}} tagColors={tagColors} />
    );

    await waitFor(() =>
      expect(screen.getByText('[translated] Test Intervention')).toBeInTheDocument()
    );
    expect(screen.queryByText('Titolo italiano')).not.toBeInTheDocument();
  });
});

describe('ProductPopup close behavior', () => {
  it('closes on Escape', async () => {
    const apiClient = jest.requireMock('@/api/client').default;
    apiClient.get.mockResolvedValue({ data: { items: [] } });
    const handleClose = jest.fn();

    render(
      <ProductPopup show={true} item={mockItem} handleClose={handleClose} tagColors={tagColors} />
    );
    await waitFor(() =>
      expect(screen.getByText('[translated] Test Intervention')).toBeInTheDocument()
    );

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(handleClose).toHaveBeenCalled();
  });
});

describe('ProductPopup template assignment', () => {
  it('leaves template assignment to the Templates tab', async () => {
    const apiClient = jest.requireMock('@/api/client').default;
    apiClient.get.mockResolvedValue({ data: [] });

    render(
      <ProductPopup show={true} item={mockItem} handleClose={() => {}} tagColors={tagColors} />
    );
    await waitFor(() =>
      expect(screen.getByText('[translated] Test Intervention')).toBeInTheDocument()
    );

    expect(screen.queryByText('Add/modify in template by diagnosis')).not.toBeInTheDocument();
    expect(apiClient.get).not.toHaveBeenCalledWith(expect.stringContaining('template-plan'));
  });
});

describe('ProductPopup private intervention', () => {
  it('shows the private-intervention lock icon and patient id badge', async () => {
    const apiClient = jest.requireMock('@/api/client').default;
    apiClient.get.mockResolvedValue({ data: { items: [] } });

    render(
      <ProductPopup
        show={true}
        item={{ ...mockItem, is_private: true, private_patient_id: 'patient-9' }}
        handleClose={() => {}}
        tagColors={tagColors}
      />
    );

    expect(await screen.findByText('Private')).toBeInTheDocument();
    expect(screen.getByText(/patient: patient-9/)).toBeInTheDocument();
  });
});

describe('ProductPopup Modal escape handling', () => {
  it('closes via the Modal onEscapeKeyDown handler when Escape is dispatched on document', async () => {
    const apiClient = jest.requireMock('@/api/client').default;
    apiClient.get.mockResolvedValue({ data: { items: [] } });
    const handleClose = jest.fn();

    render(
      <ProductPopup show={true} item={mockItem} handleClose={handleClose} tagColors={tagColors} />
    );
    await waitFor(() =>
      expect(screen.getByText('[translated] Test Intervention')).toBeInTheDocument()
    );

    fireEvent.keyDown(document, { key: 'Escape', code: 'Escape', keyCode: 27, which: 27 });
    expect(handleClose).toHaveBeenCalled();
  });
});

describe('ProductPopup translation failure', () => {
  it('falls back to the untranslated description/title when translateText rejects', async () => {
    const { translateText } = jest.requireMock('@/utils/translate');
    (translateText as jest.Mock).mockRejectedValueOnce(new Error('down'));
    const apiClient = jest.requireMock('@/api/client').default;
    apiClient.get.mockResolvedValue({ data: { items: [] } });

    render(
      <ProductPopup show={true} item={mockItem} handleClose={() => {}} tagColors={tagColors} />
    );

    expect(await screen.findByText('Test Intervention')).toBeInTheDocument();
    expect(screen.getByText('Some useful intervention description')).toBeInTheDocument();
  });

  it('skips translation entirely for an item with no description/title', async () => {
    const { translateText } = jest.requireMock('@/utils/translate');
    (translateText as jest.Mock).mockClear();

    render(
      <ProductPopup
        show={true}
        item={{ ...mockItem, title: '', description: '' }}
        handleClose={() => {}}
        tagColors={tagColors}
      />
    );

    await screen.findByText('rehab');
    expect(translateText).not.toHaveBeenCalled();
  });

  it('renders nothing when the item prop is not a valid record', () => {
    const { container } = render(
      <ProductPopup show={true} item={null} handleClose={() => {}} tagColors={tagColors} />
    );
    expect(container).toBeEmptyDOMElement();
  });
});

describe('ProductPopup media rendering', () => {
  const apiOk = () => {
    const apiClient = jest.requireMock('@/api/client').default;
    apiClient.get.mockResolvedValue({ data: { items: [] } });
  };

  it('shows "No media available" when there is no media', async () => {
    apiOk();
    render(
      <ProductPopup
        show={true}
        item={{ ...mockItem, media: [] }}
        handleClose={() => {}}
        tagColors={tagColors}
      />
    );
    expect(await screen.findByText('No media available.')).toBeInTheDocument();
  });

  it('renders a PlayableMedia player for video/audio/streaming media', async () => {
    apiOk();
    render(
      <ProductPopup
        show={true}
        item={{
          ...mockItem,
          media: [{ kind: 'external', media_type: 'video', url: 'https://x.test/video.mp4' }],
        }}
        handleClose={() => {}}
        tagColors={tagColors}
      />
    );
    expect(await screen.findByTestId('playable-media')).toBeInTheDocument();
  });

  it('renders an iframe and "Open PDF" link for pdf media with an http URL', async () => {
    apiOk();
    render(
      <ProductPopup
        show={true}
        item={{
          ...mockItem,
          media: [{ kind: 'external', media_type: 'pdf', url: 'https://x.test/doc.pdf' }],
        }}
        handleClose={() => {}}
        tagColors={tagColors}
      />
    );
    expect(await screen.findByText('Open PDF')).toBeInTheDocument();
    expect(document.querySelector('iframe')).toBeInTheDocument();
  });

  it('renders an image for image media', async () => {
    apiOk();
    render(
      <ProductPopup
        show={true}
        item={{
          ...mockItem,
          media: [{ kind: 'external', media_type: 'image', url: 'https://x.test/pic.png' }],
        }}
        handleClose={() => {}}
        tagColors={tagColors}
      />
    );
    expect(await screen.findByRole('img', { name: /Media 1/i })).toBeInTheDocument();
  });

  it('renders a Microlink preview for website/app media with an http URL', async () => {
    apiOk();
    render(
      <ProductPopup
        show={true}
        item={{
          ...mockItem,
          media: [{ kind: 'external', media_type: 'website', url: 'https://x.test/site' }],
        }}
        handleClose={() => {}}
        tagColors={tagColors}
      />
    );
    expect(await screen.findByTestId('microlink')).toHaveTextContent('https://x.test/site');
  });

  it('renders an "Open Resource" link for non-http website/app media', async () => {
    apiOk();
    render(
      <ProductPopup
        show={true}
        item={{
          ...mockItem,
          media: [{ kind: 'file', media_type: 'app', file_path: '/local/app.apk' }],
        }}
        handleClose={() => {}}
        tagColors={tagColors}
      />
    );
    expect(await screen.findByText('Open Resource')).toBeInTheDocument();
  });

  it('shows a "no playable URL" message for media without a resolvable URL', async () => {
    apiOk();
    render(
      <ProductPopup
        show={true}
        item={{
          ...mockItem,
          media: [{ kind: 'external', media_type: 'video', url: '' }],
        }}
        handleClose={() => {}}
        tagColors={tagColors}
      />
    );
    expect(
      await screen.findByText('No playable URL provided for this media item.')
    ).toBeInTheDocument();
  });
});
