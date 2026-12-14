import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom';
import FlagCommentsModal from '@/components/TherapistPatientPage/FlagCommentsModal';
import type { PatientComment } from '@/types';
import type { TherapistPatientsStore } from '@/stores/therapistPatientsStore';

jest.mock('react-i18next', () => jest.requireActual('@/__mocks__/react-i18next'));

let capturedOnChange: ((comments: PatientComment[]) => void) | undefined;
jest.mock('@/components/TherapistPatientPage/PatientCommentsContent', () => ({
  __esModule: true,
  default: ({
    patientId,
    onChange,
  }: {
    patientId: string;
    onChange?: (comments: PatientComment[]) => void;
  }) => {
    capturedOnChange = onChange;
    return <div>Comments for {patientId}</div>;
  },
}));

const makeStore = (overrides: Record<string, unknown> = {}) =>
  ({
    showFlagCommentsModal: true,
    flagCommentsPatientId: 'p1',
    flagCommentsPatientName: 'Jane Doe',
    closeFlagComments: jest.fn(),
    updateCommentSummary: jest.fn(),
    ...overrides,
  }) as unknown as TherapistPatientsStore;

describe('FlagCommentsModal', () => {
  it('does not render when the store says the modal is hidden', () => {
    render(<FlagCommentsModal store={makeStore({ showFlagCommentsModal: false })} />);
    expect(screen.queryByText('Comments')).not.toBeInTheDocument();
  });

  it('renders the title, the patient name and that patient’s comments', () => {
    render(<FlagCommentsModal store={makeStore()} />);
    expect(screen.getByText('Comments')).toBeInTheDocument();
    expect(screen.getByText('Jane Doe')).toBeInTheDocument();
    expect(screen.getByText('Comments for p1')).toBeInTheDocument();
  });

  it('updates the row summary for the modal patient when the comments change', () => {
    const store = makeStore();
    render(<FlagCommentsModal store={store} />);
    const list = [{ text: 'x', created_at: null, commented_by: 'A' }];

    capturedOnChange?.(list);

    expect(store.updateCommentSummary).toHaveBeenCalledWith('p1', list);
  });

  it('calls closeFlagComments when the dialog is dismissed', () => {
    const store = makeStore();
    render(<FlagCommentsModal store={store} />);
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(store.closeFlagComments).toHaveBeenCalled();
  });
});
