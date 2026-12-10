/**
 * What the Privacy & data page shows from the preferences and the activity record.
 */

/**
 * How long a conversation is kept, by the `retention` value the server stores
 * (backend/store.py): the label of the option and the rule it states.
 */
export const RETENTION_OPTIONS = [
	{
		value: 'none',
		label: 'Do not keep',
		rule: 'Deleted when you close the conversation or after 24 hours idle.'
	},
	{
		value: '30d',
		label: '30 days',
		rule: 'Deleted once 30 days pass without a new message.'
	},
	{
		value: 'forever',
		label: 'Until you delete your portfolio or account',
		rule: 'Closing a conversation does not delete it.'
	}
];

/** The time of an activity entry in the reader's locale, or the stored text when it is not a time. */
export function activityTime(at, locale) {
	if (typeof at !== 'string') return '';
	const moment = new Date(at);
	if (Number.isNaN(moment.getTime())) return at;
	return moment.toLocaleString(locale, { dateStyle: 'medium', timeStyle: 'short' });
}
