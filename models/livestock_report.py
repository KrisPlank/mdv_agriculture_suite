from odoo import _, fields, models, tools
from odoo.exceptions import ValidationError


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


class AgriAnimalSaleReport(models.Model):
    _name = 'mdv.agri.animal.sale.report'
    _description = 'Sheep and Goats Sales Analysis'
    _auto = False
    _order = 'date desc, sale_id, animal_id'

    sale_id = fields.Many2one('mdv.agri.animal.sale', readonly=True)
    sale_line_id = fields.Many2one('mdv.agri.animal.sale.line', readonly=True)
    invoice_id = fields.Many2one('account.move', readonly=True)
    date = fields.Date(readonly=True)
    partner_id = fields.Many2one('res.partner', 'Customer', readonly=True)
    animal_id = fields.Many2one('mdv.agri.animal', readonly=True)
    description = fields.Char(readonly=True)
    herd_id = fields.Many2one('mdv.agri.herd', readonly=True)
    farm_id = fields.Many2one('mdv.agri.farm', readonly=True)
    species_id = fields.Many2one('mdv.agri.animal.species', readonly=True)
    breed_id = fields.Many2one('mdv.agri.animal.breed', readonly=True)
    dam_id = fields.Many2one('mdv.agri.animal', readonly=True)
    sire_id = fields.Many2one('mdv.agri.animal', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    currency_id = fields.Many2one('res.currency', readonly=True)
    animal_count = fields.Integer('Animals Sold', readonly=True, aggregator='sum')
    price_per_animal = fields.Monetary(
        'Price per Animal', currency_field='currency_id', readonly=True, aggregator='avg')
    revenue = fields.Monetary('Revenue', currency_field='currency_id', readonly=True, aggregator='sum')

    def _backfill_existing_sales(self):
        animals = self.env['mdv.agri.animal'].search([
            ('sale_id', '!=', False),
            ('sale_line_id', '=', False),
        ])
        for animal in animals:
            lines = animal.sale_id.line_ids.filtered(lambda line: animal in line.animal_ids)
            if len(lines) != 1:
                raise ValidationError(_(
                    'Could not identify exactly one sale line for animal %(animal)s in sale %(sale)s.',
                    animal=animal.display_name,
                    sale=animal.sale_id.display_name,
                ))
            animal.write({
                'sale_line_id': lines.id,
                'sale_herd_id': animal.herd_id.id,
                'sale_farm_id': animal.farm_id.id,
            })

    def init(self):
        self._backfill_existing_sales()
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE OR REPLACE VIEW %s AS (
                SELECT ROW_NUMBER() OVER (
                           ORDER BY sale.date, sale.id, sale_line.id, animal.id
                       ) AS id,
                       sale.id AS sale_id, sale_line.id AS sale_line_id, sale.invoice_id,
                       sale.date, sale.partner_id, animal.id AS animal_id, sale_line.description,
                       animal.sale_herd_id AS herd_id, animal.sale_farm_id AS farm_id,
                       animal.species_id, animal.breed_id, animal.dam_id, animal.sire_id,
                       sale.company_id, company.currency_id,
                       1 AS animal_count, sale_line.price_per_animal,
                       sale_line.price_per_animal AS revenue
                FROM mdv_agri_animal_sale sale
                JOIN mdv_agri_animal_sale_line sale_line ON sale_line.sale_id = sale.id
                JOIN mdv_agri_animal animal ON animal.sale_line_id = sale_line.id
                JOIN mdv_agri_herd herd ON herd.id = animal.sale_herd_id
                JOIN res_company company ON company.id = sale.company_id
                WHERE sale.state = 'sold' AND herd.herd_type = 'small_ruminant'
            )""" % self._table)


class AgriBroilerReport(models.Model):
    _name = 'mdv.agri.broiler.report'
    _description = 'Broiler Flock Analysis'
    _auto = False
    _order = 'placement_date desc, herd_id'

    herd_id = fields.Many2one('mdv.agri.herd', readonly=True)
    farm_id = fields.Many2one('mdv.agri.farm', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    currency_id = fields.Many2one('res.currency', readonly=True)
    status = fields.Selection([('active', 'Active'), ('closed', 'Closed')], readonly=True)
    placement_date = fields.Date(readonly=True)
    closeout_date = fields.Date(readonly=True)
    initial_count = fields.Integer('Chicks Placed', readonly=True, aggregator='sum')
    mortality_count = fields.Integer('Mortality (including culls)', readonly=True, aggregator='sum')
    sold_count = fields.Integer('Birds Sold', readonly=True, aggregator='sum')
    price_per_bird = fields.Monetary('Average Price per Bird', currency_field='currency_id', readonly=True,
                                     aggregator='avg')
    average_weight_lb = fields.Float('Average Weight per Bird (lb)', readonly=True, aggregator='avg', digits=(16, 2))
    income = fields.Monetary('Income', currency_field='currency_id', readonly=True, aggregator='sum')
    feed_consumed_lb = fields.Float('Feed Consumed (lb)', readonly=True, aggregator='sum', digits=(16, 2))
    feed_cost = fields.Monetary('Feed Cost', currency_field='currency_id', readonly=True, aggregator='sum')
    vet_cost = fields.Monetary('Vet Cost', currency_field='currency_id', readonly=True, aggregator='sum')
    total_expenses = fields.Monetary('Total Expenses', currency_field='currency_id', readonly=True,
                                     aggregator='sum')
    cost_per_bird = fields.Monetary('Cost per Bird', currency_field='currency_id', readonly=True,
                                    aggregator='avg')
    profit_per_bird = fields.Monetary('Profit per Bird', currency_field='currency_id', readonly=True,
                                      aggregator='avg')
    cull_live_weight_lb = fields.Float('Estimated Cull Weight (lb)', readonly=True, aggregator='sum', digits=(16, 2))
    live_weight_gained_lb = fields.Float('Live Weight Gained (lb)', readonly=True, aggregator='sum', digits=(16, 2))
    feed_conversion_rate = fields.Float('Feed Conversion Rate', readonly=True, aggregator='avg', digits=(16, 3))

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE OR REPLACE VIEW %s AS (
                WITH sales AS (
                    SELECT herd_id,
                           SUM(animals_sold) AS sold_count,
                           SUM(animals_sold * price_per_animal) AS income,
                           SUM(animals_sold * average_weight) AS sold_live_weight_lb,
                           SUM(animals_sold * price_per_animal) / NULLIF(SUM(animals_sold), 0)
                               AS price_per_bird,
                           SUM(animals_sold * average_weight) / NULLIF(SUM(animals_sold), 0)
                               AS average_weight_lb
                    FROM mdv_agri_herd_closeout_batch
                    GROUP BY herd_id
                ), mortality AS (
                    SELECT herd.id AS herd_id,
                           COALESCE(SUM(event.count) FILTER (
                               WHERE event.id IS DISTINCT FROM herd.closeout_mortality_id
                           ), 0) + herd.closeout_culls AS mortality_count
                    FROM mdv_agri_herd herd
                    LEFT JOIN mdv_agri_mortality event ON event.herd_id = herd.id
                    GROUP BY herd.id, herd.closeout_mortality_id, herd.closeout_culls
                ), feed AS (
                    SELECT herd_id, SUM(quantity_lb) AS feed_consumed_lb, SUM(amount) AS feed_cost
                    FROM mdv_agri_feed_log
                    WHERE state = 'done'
                    GROUP BY herd_id
                ), veterinary AS (
                    SELECT herd_id, SUM(amount) AS vet_cost
                    FROM mdv_agri_cost_line
                    WHERE cost_type = 'vet'
                    GROUP BY herd_id
                ), flock_totals AS (
                          SELECT herd.id AS herd_id, herd.farm_id, herd.company_id, company.currency_id,
                              herd.status,
                           herd.placement_date, herd.closeout_date, herd.initial_count,
                           COALESCE(mortality.mortality_count, 0) AS mortality_count,
                           COALESCE(sales.sold_count, 0) AS sold_count,
                           sales.price_per_bird, sales.average_weight_lb,
                           COALESCE(sales.income, 0.0) AS income,
                           COALESCE(feed.feed_consumed_lb, 0.0) AS feed_consumed_lb,
                           COALESCE(feed.feed_cost, 0.0) AS feed_cost,
                           COALESCE(veterinary.vet_cost, 0.0) AS vet_cost,
                           COALESCE(sales.sold_live_weight_lb, 0.0) AS sold_live_weight_lb,
                           herd.closeout_culls * COALESCE(sales.average_weight_lb, 0.0) AS cull_live_weight_lb,
                           herd.initial_count * 0.1 AS initial_live_weight_lb
                    FROM mdv_agri_herd herd
                    JOIN res_company company ON company.id = herd.company_id
                    LEFT JOIN sales ON sales.herd_id = herd.id
                    LEFT JOIN mortality ON mortality.herd_id = herd.id
                    LEFT JOIN feed ON feed.herd_id = herd.id
                    LEFT JOIN veterinary ON veterinary.herd_id = herd.id
                    WHERE herd.herd_type = 'broilers' AND herd.is_flock
                )
                 SELECT herd_id AS id, herd_id, farm_id, company_id, currency_id, status,
                       placement_date, closeout_date, initial_count, mortality_count, sold_count,
                       price_per_bird, average_weight_lb, income, feed_consumed_lb, feed_cost, vet_cost,
                       feed_cost + vet_cost AS total_expenses,
                       CASE WHEN sold_count > 0 THEN (feed_cost + vet_cost) / sold_count
                           ELSE NULL END AS cost_per_bird,
                       CASE WHEN sold_count > 0 THEN (income - feed_cost - vet_cost) / sold_count
                           ELSE NULL END AS profit_per_bird,
                       cull_live_weight_lb,
                       CASE WHEN status = 'closed'
                           THEN sold_live_weight_lb + cull_live_weight_lb - initial_live_weight_lb
                           ELSE NULL END AS live_weight_gained_lb,
                       CASE WHEN status = 'closed'
                                AND sold_live_weight_lb + cull_live_weight_lb - initial_live_weight_lb > 0
                            THEN feed_consumed_lb /
                                 (sold_live_weight_lb + cull_live_weight_lb - initial_live_weight_lb)
                            ELSE NULL END AS feed_conversion_rate
                FROM flock_totals
            )""" % self._table)