// Turns the category rows into the block of text the prompt needs, and puts
// the ticket back on the item.
//
// The ticket has to be re-read from Validate Request: this node's input is
// whatever Get Categories returned, one item per table row, and the request
// that started the run is no longer on it.

const ticket = $('Validate Request').first().json;

// Get Categories has "Always Output Data" on, so an empty table arrives as one
// empty item rather than as nothing. Rows without a name, and rows switched
// off with active = false, are skipped.
const categories = $input.all()
  .map((item) => item.json)
  .filter((row) => typeof row.category === 'string' && row.category.trim() && row.active !== false)
  .map((row) => ({
    category: row.category.trim(),
    definition: typeof row.definition === 'string' ? row.definition.trim() : '',
  }));

// "other" always exists, whatever the table holds: the model needs somewhere
// honest to put a ticket that fits nothing, and Normalise Result needs a
// category it can fall back to.
if (!categories.some((c) => c.category === 'other')) {
  categories.push({ category: 'other', definition: 'Anything that fits none of the categories above.' });
}

return [{
  json: {
    ticket_id: ticket.ticket_id,
    subject: ticket.subject,
    body: ticket.body,
    word_count: ticket.word_count,
    categories: categories.map((c) => c.category),
    category_block: categories.map((c) => `- ${c.category}: ${c.definition}`).join('\n'),
  },
}];
