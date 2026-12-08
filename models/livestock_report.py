from odoo import fields, models, tools


class AgriLambingReport(models.Model):
    _name = 'mdv.agri.lambing.report'
    _description = 'Livestock Lambing Analysis'
    _auto = False
    _order = 'birth_date desc, breeding_id, offspring_id'

    breeding_id = fields.Many2one('mdv.agri.breeding', readonly=True)
    offspring_id = fields.Many2one('mdv.agri.animal', readonly=True)
    birth_date = fields.Date(readonly=True)
    herd_id = fields.Many2one('mdv.agri.herd', readonly=True)
    farm_id = fields.Many2one('mdv.agri.farm', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    dam_id = fields.Many2one('mdv.agri.animal', readonly=True)
    sire_id = fields.Many2one('mdv.agri.animal', readonly=True)
    breed_id = fields.Many2one('mdv.agri.animal.breed', readonly=True)
    kid_count = fields.Integer('Kids Born', readonly=True)
    birth_weight_kg = fields.Float('Birth Weight (kg)', readonly=True, aggregator='avg', digits=(16, 2))

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE OR REPLACE VIEW %s AS (
                SELECT kid.id AS id, breeding.id AS breeding_id, kid.id AS offspring_id,
                       kid.birth_date, breeding.herd_id, herd.farm_id, breeding.company_id,
                       breeding.animal_id AS dam_id, breeding.sire_id, dam.breed_id,
                       1 AS kid_count, birth_weight.weight_kg AS birth_weight_kg
                FROM mdv_agri_breeding breeding
                JOIN mdv_agri_animal kid ON kid.mdv_breeding_id = breeding.id
                JOIN mdv_agri_animal dam ON dam.id = breeding.animal_id
                LEFT JOIN mdv_agri_herd herd ON herd.id = breeding.herd_id
                LEFT JOIN LATERAL (
                    SELECT weight.weight_kg
                    FROM mdv_agri_animal_weight weight
                    WHERE weight.animal_id = kid.id AND weight.date = kid.birth_date
                    ORDER BY weight.id
                    LIMIT 1
                ) birth_weight ON TRUE
                WHERE breeding.state = 'delivered' AND kid.birth_date IS NOT NULL
            )""" % self._table)