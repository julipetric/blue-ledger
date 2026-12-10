/**
 * What the Privacy & data page shows from the preferences and the activity record.
 */

/**
 * How long a conversation is kept, by the `retention` value the server stores
 * (backend/store.py): the catalog keys of the option's label and of the rule it states; the page
 * shows them through `tm()`.
 */
export const RETENTION_OPTIONS = [
	{
		value: 'none',
		label: 'format.retention.none.label',
		rule: 'format.retention.none.rule'
	},
	{
		value: '30d',
		label: 'format.retention.30d.label',
		rule: 'format.retention.30d.rule'
	},
	{
		value: 'forever',
		label: 'format.retention.forever.label',
		rule: 'format.retention.forever.rule'
	}
];

/** The time of an activity entry in the reader's locale, or the stored text when it is not a time. */
export function activityTime(at, locale) {
	if (typeof at !== 'string') return '';
	const moment = new Date(at);
	if (Number.isNaN(moment.getTime())) return at;
	return moment.toLocaleString(locale, { dateStyle: 'medium', timeStyle: 'short' });
}
