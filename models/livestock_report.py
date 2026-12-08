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


class AgriAnimalHealthReport(models.Model):
    _name = 'mdv.agri.animal.health.report'
    _description = 'Livestock Animal Health Analysis'
    _auto = False
    _order = 'date desc, event_type, source_id'

    date = fields.Date(readonly=True)
    event_type = fields.Selection([('vet', 'Veterinary Cost'), ('mortality', 'Mortality')], readonly=True)
    source_id = fields.Integer(readonly=True)
    animal_id = fields.Many2one('mdv.agri.animal', readonly=True)
    animal_breed_id = fields.Many2one('mdv.agri.animal.breed', readonly=True)
    animal_dam_id = fields.Many2one('mdv.agri.animal', readonly=True)
    animal_sire_id = fields.Many2one('mdv.agri.animal', readonly=True)
    herd_id = fields.Many2one('mdv.agri.herd', readonly=True)
    farm_id = fields.Many2one('mdv.agri.farm', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    currency_id = fields.Many2one('res.currency', readonly=True)
    description = fields.Char(readonly=True)
    mortality_cause = fields.Selection([
        ('disease', 'Disease'), ('injury', 'Injury'), ('predator', 'Predator'),
        ('weather', 'Heat / Cold Stress'), ('birth', 'Birth Complication'),
        ('culled', 'Culled'), ('unknown', 'Unknown'),
    ], readonly=True)
    mortality_count = fields.Integer('Deaths', readonly=True, aggregator='sum')
    vet_cost = fields.Monetary('Vet Cost', currency_field='currency_id', readonly=True, aggregator='sum')

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE OR REPLACE VIEW %s AS (
                SELECT ROW_NUMBER() OVER (ORDER BY events.date, events.event_type, events.source_id) AS id,
                       events.date, events.event_type, events.source_id, events.animal_id,
                       events.animal_breed_id, events.animal_dam_id, events.animal_sire_id,
                       events.herd_id, events.farm_id, events.company_id, events.currency_id,
                       events.description, events.mortality_cause, events.mortality_count, events.vet_cost
                FROM (
                    SELECT cost.id AS source_id, cost.date, 'vet'::varchar AS event_type,
                           cost.animal_id, animal.breed_id AS animal_breed_id,
                           animal.dam_id AS animal_dam_id, animal.sire_id AS animal_sire_id,
                           cost.herd_id, herd.farm_id, herd.company_id, company.currency_id,
                           cost.name AS description, NULL::varchar AS mortality_cause,
                           0 AS mortality_count, cost.amount AS vet_cost
                    FROM mdv_agri_cost_line cost
                    JOIN mdv_agri_herd herd ON herd.id = cost.herd_id
                    JOIN mdv_agri_animal animal ON animal.id = cost.animal_id
                    JOIN res_company company ON company.id = herd.company_id
                    WHERE cost.cost_type = 'vet' AND herd.herd_type = 'small_ruminant'
                    UNION ALL
                    SELECT mortality.id AS source_id, mortality.date, 'mortality'::varchar AS event_type,
                           mortality.animal_id, animal.breed_id AS animal_breed_id,
                           animal.dam_id AS animal_dam_id, animal.sire_id AS animal_sire_id,
                           mortality.herd_id, herd.farm_id, herd.company_id, company.currency_id,
                           'Mortality' AS description, mortality.cause AS mortality_cause,
                           mortality.count AS mortality_count, 0.0 AS vet_cost
                    FROM mdv_agri_mortality mortality
                    JOIN mdv_agri_herd herd ON herd.id = mortality.herd_id
                    LEFT JOIN mdv_agri_animal animal ON animal.id = mortality.animal_id
                    JOIN res_company company ON company.id = herd.company_id
                    WHERE herd.herd_type = 'small_ruminant'
                ) events
            )""" % self._table)