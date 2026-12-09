import React from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { InterventionMetaRow, RatingSummary } from '@/components/common/InterventionMeta';

describe('InterventionMetaRow', () => {
  it('joins type, languages and rating with separators', () => {
    const { container } = render(
      <InterventionMetaRow typeLabel="Video" languages={['de', 'en']} rating={3} ratingCount={4} />
    );
    expect(container).toHaveTextContent('Video·DE, EN·3.0 (4)');
  });

  it('shows the average to one decimal with the count', () => {
    render(<InterventionMetaRow languages={[]} rating={4.25} ratingCount={12} />);
    expect(screen.getByTestId('compact-rating')).toHaveTextContent('4.3 (12)');
  });

  it.each([
    [null, 0],
    [0, 0],
    [4, 0],
  ])('shows no rating for rating %p with count %p', (rating, count) => {
    render(
      <InterventionMetaRow typeLabel="Video" languages={[]} rating={rating} ratingCount={count} />
    );
    expect(screen.queryByTestId('compact-rating')).not.toBeInTheDocument();
  });

  it('leaves out missing parts without a dangling separator', () => {
    const { container } = render(<InterventionMetaRow typeLabel="Video" languages={[]} />);
    expect(container).toHaveTextContent(/^Video$/);
  });
});

describe('RatingSummary', () => {
  it('shows the all-patients rating on one line', () => {
    render(<RatingSummary rating={4.5} count={6} />);
    const summary = screen.getByTestId('rating-summary');
    expect(summary).toHaveTextContent(/^4\.5 \(6\)$/);
  });

  it('renders nothing when nobody has rated', () => {
    const { container } = render(<RatingSummary rating={null} count={0} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("appends the patient's own rating when the patient has rated", () => {
    render(<RatingSummary rating={4} count={6} patientRating={2} patientCount={1} />);
    expect(screen.getByTestId('rating-summary')).toHaveTextContent(
      'All 4.0 (6)·This patient 2.0 (1)'
    );
  });
});
