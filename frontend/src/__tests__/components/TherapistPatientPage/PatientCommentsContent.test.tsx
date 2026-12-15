import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom';
import PatientCommentsContent from '@/components/TherapistPatientPage/PatientCommentsContent';
import { usePatientComments } from '@/hooks/usePatientComments';
import type { PatientComment } from '@/types';

jest.mock('react-i18next', () => jest.requireActual('@/__mocks__/react-i18next'));
jest.mock('@/hooks/usePatientComments', () => ({ usePatientComments: jest.fn() }));

const comment = (overrides: Partial<PatientComment> = {}): PatientComment => ({
  text: 'Called patient, left voicemail.',
  created_at: '2026-01-01T10:00:00Z',
  commented_by: 'Dr. House',
  ...overrides,
});

const mockHook = (overrides: Record<string, unknown> = {}) => {
  const state = {
    comments: [] as PatientComment[],
    loading: false,
    error: '',
    submitting: false,
    draft: '',
    setDraft: jest.fn(),
    addComment: jest.fn(),
    ...overrides,
  };
  (usePatientComments as jest.Mock).mockReturnValue(state);
  return state;
};

const placeholder = 'e.g. Called patient, left voicemail.';

describe('PatientCommentsContent', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('loads the comments of the given patient and forwards onChange', () => {
    mockHook();
    const onChange = jest.fn();
    render(<PatientCommentsContent patientId="p1" onChange={onChange} />);
    expect(usePatientComments).toHaveBeenCalledWith('p1', onChange);
  });

  it('reflects the draft and calls setDraft as the therapist types', () => {
    const state = mockHook({ draft: 'draft text' });
    render(<PatientCommentsContent patientId="p1" />);
    const box = screen.getByPlaceholderText(placeholder);
    expect(box).toHaveValue('draft text');

    fireEvent.change(box, { target: { value: 'Called again.' } });

    expect(state.setDraft).toHaveBeenCalledWith('Called again.');
  });

  it('disables Add comment for an empty or whitespace-only draft', () => {
    mockHook({ draft: '   ' });
    render(<PatientCommentsContent patientId="p1" />);
    expect(screen.getByRole('button', { name: 'Add comment' })).toBeDisabled();
  });

  it('calls addComment when the form is submitted', () => {
    const state = mockHook({ draft: 'Called patient.' });
    render(<PatientCommentsContent patientId="p1" />);
    fireEvent.click(screen.getByRole('button', { name: 'Add comment' }));
    expect(state.addComment).toHaveBeenCalled();
  });

  it('shows "Adding..." and disables the textarea while submitting', () => {
    mockHook({ draft: 'hello', submitting: true });
    render(<PatientCommentsContent patientId="p1" />);
    expect(screen.getByRole('button', { name: 'Adding...' })).toBeDisabled();
    expect(screen.getByPlaceholderText(placeholder)).toBeDisabled();
  });

  it('shows the error', () => {
    mockHook({ error: 'Failed to add comment.' });
    render(<PatientCommentsContent patientId="p1" />);
    expect(screen.getByText('Failed to add comment.')).toBeInTheDocument();
  });

  it('shows a loading state instead of the history while loading', () => {
    mockHook({ loading: true });
    render(<PatientCommentsContent patientId="p1" />);
    expect(screen.queryByText('No comments yet.')).not.toBeInTheDocument();
  });

  it('shows "No comments yet." when there is no history', () => {
    mockHook();
    render(<PatientCommentsContent patientId="p1" />);
    expect(screen.getByText('No comments yet.')).toBeInTheDocument();
  });

  it('renders each comment with its author and text, falling back to "Unknown"', () => {
    mockHook({
      comments: [comment(), comment({ text: 'Second call', commented_by: '' })],
    });
    render(<PatientCommentsContent patientId="p1" />);
    expect(screen.getByText('Dr. House')).toBeInTheDocument();
    expect(screen.getByText('Called patient, left voicemail.')).toBeInTheDocument();
    expect(screen.getByText('Second call')).toBeInTheDocument();
    expect(screen.getByText('Unknown')).toBeInTheDocument();
  });
});
