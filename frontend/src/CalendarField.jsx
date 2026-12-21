import React from 'react';

export default function CalendarField(props) {
  return (
    <span className="calendar-field">
      <input {...props} />
    </span>
  );
}
