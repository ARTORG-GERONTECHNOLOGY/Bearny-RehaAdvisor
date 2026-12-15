import { fireEvent, render, screen } from '@testing-library/react';
import InterventionMediaViewer from '@/components/common/InterventionMediaViewer';
import type { InterventionMedia } from '@/utils/interventions';

jest.mock('react-i18next', () => jest.requireActual('@/__mocks__/react-i18next'));
const mockPlayerUrls: string[] = [];
jest.mock('react-player', () =>
  Object.assign(
    function ReactPlayer(props: { url: string }) {
      mockPlayerUrls.push(props.url);
      return <div data-testid="video-player" data-url={props.url} />;
    },
    { canPlay: jest.requireActual('react-player').default.canPlay }
  )
);
jest.mock(
  'react-audio-player',
  () =>
    function ReactAudioPlayer() {
      return <div data-testid="audio-player" />;
    }
);

const video = (title: string, i = 0): InterventionMedia => ({
  kind: 'external',
  media_type: 'video',
  url: `https://example.com/${i}.mp4`,
  title,
});

describe('InterventionMediaViewer', () => {
  it('says so when there is no media', () => {
    render(<InterventionMediaViewer media={[]} />);
    expect(screen.getByText('No media available.')).toBeInTheDocument();
  });

  it('renders a player for video media, labelled with its title', () => {
    render(<InterventionMediaViewer media={[video('Warm-up')]} />);
    expect(screen.getByText('Warm-up')).toBeInTheDocument();
    expect(screen.getByTestId('video-player')).toHaveAttribute(
      'data-url',
      'https://example.com/0.mp4'
    );
  });

  it('renders an iframe and an Open PDF link for pdf media', () => {
    render(
      <InterventionMediaViewer
        media={[{ kind: 'file', media_type: 'pdf', file_url: 'https://example.com/doc.pdf' }]}
      />
    );
    expect(screen.getByTitle('Media 1').tagName).toBe('IFRAME');
    expect(screen.getByRole('link', { name: 'Open PDF: Media 1' })).toHaveAttribute(
      'href',
      'https://example.com/doc.pdf'
    );
  });

  it('shows a pdf as one Open PDF button where the browser has no PDF viewer', () => {
    Object.defineProperty(navigator, 'pdfViewerEnabled', { value: false, configurable: true });
    try {
      render(
        <InterventionMediaViewer
          media={[{ kind: 'file', media_type: 'pdf', file_url: 'https://example.com/doc.pdf' }]}
        />
      );
      expect(document.querySelector('iframe')).not.toBeInTheDocument();
      const links = screen.getAllByRole('link', { name: /Open PDF/ });
      expect(links).toHaveLength(1);
      expect(links[0]).toHaveAttribute('href', 'https://example.com/doc.pdf');
    } finally {
      delete (navigator as { pdfViewerEnabled?: boolean }).pdfViewerEnabled;
    }
  });

  it('renders no iframe and no link for a pdf without an http URL', () => {
    render(
      <InterventionMediaViewer
        media={[{ kind: 'file', media_type: 'pdf', file_path: '/doc.pdf' }]}
      />
    );
    expect(document.querySelector('iframe')).not.toBeInTheDocument();
    expect(screen.queryByText('Open PDF')).not.toBeInTheDocument();
  });

  it('renders an image for image media', () => {
    render(
      <InterventionMediaViewer
        media={[{ kind: 'external', media_type: 'image', url: 'https://example.com/a.png' }]}
      />
    );
    expect(screen.getByRole('img', { name: 'Media 1' })).toHaveAttribute(
      'src',
      'https://example.com/a.png'
    );
  });

  it('offers an Open link button for a website, as the patient sees it', () => {
    render(
      <InterventionMediaViewer
        media={[{ kind: 'external', media_type: 'website', url: 'https://example.com/site' }]}
      />
    );
    expect(screen.getByText('Open link').closest('a')).toHaveAttribute(
      'href',
      'https://example.com/site'
    );
  });

  it('prefers the Spotify embed URL for streaming media', () => {
    render(
      <InterventionMediaViewer
        media={[
          {
            kind: 'external',
            media_type: 'streaming',
            provider: 'spotify',
            embed_url: 'https://open.spotify.com/embed/track/1',
            url: 'https://open.spotify.com/track/1',
            title: 'A Song',
          },
        ]}
      />
    );
    expect(screen.getByTitle('A Song')).toHaveAttribute(
      'src',
      'https://open.spotify.com/embed/track/1'
    );
  });

  it('starts the player afresh when the media list changes, e.g. after a language switch', () => {
    const { rerender } = render(
      <InterventionMediaViewer
        media={[{ kind: 'external', media_type: 'audio', url: 'https://example.com/a.mp3' }]}
      />
    );
    expect(screen.getByTestId('audio-player')).toBeInTheDocument();

    rerender(
      <InterventionMediaViewer
        media={[
          { kind: 'external', media_type: 'video', url: 'https://youtube.com/watch?v=dQw4w9WgXcQ' },
        ]}
      />
    );
    expect(screen.getByTestId('video-player')).toHaveAttribute(
      'data-url',
      'https://youtube.com/watch?v=dQw4w9WgXcQ'
    );
  });

  describe('carousel', () => {
    it('shows no carousel controls for a single item', () => {
      render(<InterventionMediaViewer media={[video('Only')]} />);
      expect(screen.queryByTestId('media-carousel')).not.toBeInTheDocument();
      expect(screen.queryByTestId('media-prev')).not.toBeInTheDocument();
    });

    it('shows one item at a time with prev/next and a counter', () => {
      render(<InterventionMediaViewer media={[video('Video A', 0), video('Video B', 1)]} />);

      expect(screen.getByText('1 / 2')).toBeInTheDocument();
      expect(screen.getByText('Video A')).toBeInTheDocument();
      expect(screen.queryByText('Video B')).not.toBeInTheDocument();
      expect(screen.getByTestId('media-prev')).toBeDisabled();

      fireEvent.click(screen.getByTestId('media-next'));
      expect(screen.getByText('2 / 2')).toBeInTheDocument();
      expect(screen.getByText('Video B')).toBeInTheDocument();
      expect(screen.getByTestId('media-next')).toBeDisabled();

      fireEvent.click(screen.getByTestId('media-prev'));
      expect(screen.getByText('1 / 2')).toBeInTheDocument();
    });

    it('puts the navigation above the media, so it stays in place between items', () => {
      render(<InterventionMediaViewer media={[video('Video A', 0), video('Video B', 1)]} />);
      const next = screen.getByTestId('media-next');
      const player = screen.getByTestId('video-player');
      expect(next.compareDocumentPosition(player) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    });

    it('jumps to an item from its dot', () => {
      render(
        <InterventionMediaViewer media={[video('A', 0), video('B', 1), video('Video C', 2)]} />
      );
      fireEvent.click(screen.getByTestId('media-dot-2'));
      expect(screen.getByText('3 / 3')).toBeInTheDocument();
      expect(screen.getByTestId('media-dot-2')).toHaveAttribute('aria-selected', 'true');
      expect(screen.getByText('Video C')).toBeInTheDocument();
    });

    it('drops the dots above 7 items but keeps the counter', () => {
      const media = Array.from({ length: 8 }, (_, i) => video(`V${i}`, i));
      render(<InterventionMediaViewer media={media} />);
      expect(screen.queryByTestId('media-dot-0')).not.toBeInTheDocument();
      expect(screen.getByText('1 / 8')).toBeInTheDocument();
    });

    it('never draws the new list at the old position, not even for one frame', () => {
      const { rerender } = render(
        <InterventionMediaViewer media={[video('A', 0), video('B', 1), video('C', 2)]} />
      );
      fireEvent.click(screen.getByTestId('media-dot-2'));
      mockPlayerUrls.length = 0;

      const next = [video('D', 10), video('E', 11), video('F', 12)];
      rerender(<InterventionMediaViewer media={next} />);

      expect(mockPlayerUrls).not.toContain(next[2].url);
      expect(screen.getByText('D')).toBeInTheDocument();
    });

    it('keeps the current item when the same list is rebuilt, e.g. after a refetch', () => {
      const { rerender } = render(
        <InterventionMediaViewer media={[video('A', 0), video('B', 1), video('C', 2)]} />
      );
      fireEvent.click(screen.getByTestId('media-dot-2'));

      rerender(<InterventionMediaViewer media={[video('A', 0), video('B', 1), video('C', 2)]} />);

      expect(screen.getByText('3 / 3')).toBeInTheDocument();
      expect(screen.getByText('C')).toBeInTheDocument();
    });

    it('goes back to the first item when the media list changes', () => {
      const { rerender } = render(
        <InterventionMediaViewer media={[video('A', 0), video('B', 1)]} />
      );
      fireEvent.click(screen.getByTestId('media-next'));
      rerender(<InterventionMediaViewer media={[video('C', 0), video('D', 1)]} />);
      expect(screen.getByText('1 / 2')).toBeInTheDocument();
      expect(screen.getByText('C')).toBeInTheDocument();
    });
  });
});
