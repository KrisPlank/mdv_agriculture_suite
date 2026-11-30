from . import models
from . import wizard
from . import controllers


def uninstall_hook(env):
	grade_model = env['mdv.agri.quality.grade'].sudo().with_context(lang='en_US')
	defaults = {
		'A': ('Grade A', 10, 1.0),
		'B': ('Grade B', 20, 0.85),
		'C': ('Grade C / Feed', 30, 0.6),
	}
	grades = grade_model.search([('code', 'in', list(defaults))])
	for grade in grades:
		name, sequence, price_factor = defaults[grade.code]
		if (grade.name == name and grade.sequence == sequence
				and abs(grade.price_factor - price_factor) < 1e-9):
			grade.unlink()
