const sentenceParts = /[^、。！？]+[、。！？]*[」』）】〉》〕]*|[、。！？]+[」』）】〉》〕]*/gu;

// Prefer punctuation boundaries without adding spaces or hard line breaks.
export default function Prose({ children }) {
  if (typeof children !== 'string') return children;
  const parts = children.match(sentenceParts);
  if (!parts || parts.length < 2) return children;
  return parts.map((part, index) => (
    <span className="prose-clause" key={index}>
      {part}
    </span>
  ));
}
