from datetime import timedelta

from psycopg2 import IntegrityError

from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, tagged
from odoo.tools import mute_logger

from .common import AgriCommon


@tagged('post_install', '-at_install')
class TestLivestock(AgriCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.herd = cls.env['mdv.agri.herd'].create({
            'name': 'Test Dairy', 'farm_id': cls.farm.id, 'species_id': cls.cattle.id, 'herd_type': 'dairy',
            'ration_line_ids': [Command.create({'product_id': cls.feed.id, 'qty_per_head': 8.0})]})
        Animal = cls.env['mdv.agri.animal']
        cls.bull = Animal.create({'tag': 'T-900', 'name': 'Bull', 'species_id': cls.cattle.id, 'sex': 'male',
                                  'farm_id': cls.farm.id})
        cls.cow = Animal.create({'tag': 'T-101', 'name': 'Daisy', 'species_id': cls.cattle.id, 'sex': 'female',
                                 'herd_id': cls.herd.id, 'lactation_status': 'lactating',
                                 'birth_date': cls.today - timedelta(days=1500)})
        cls.cow2 = Animal.create({'tag': 'T-102', 'name': 'Bella', 'species_id': cls.cattle.id, 'sex': 'female',
                                  'herd_id': cls.herd.id, 'birth_date': cls.today - timedelta(days=1200)})
        cls.flock = cls.env['mdv.agri.herd'].create({
            'name': 'Test Layers', 'farm_id': cls.farm.id, 'species_id': cls.poultry.id, 'herd_type': 'layers',
            'is_flock': True, 'initial_count': 1000, 'placement_date': cls.today - timedelta(days=150)})
        cls.animal_sales_account = cls.env['account.account'].create({
            'name': 'Test Animal Sales Income', 'code': 'TAS001', 'account_type': 'income',
            'company_id': cls.company.id,
        })

    def test_herd_counts(self):
        self.assertEqual(self.herd.current_count, 2)
        self.assertEqual(self.cow.farm_id, self.farm, 'farm follows the herd')
        self.assertEqual(self.flock.current_count, 1000)
        self.assertEqual(self.flock.age_weeks, 21)

    def test_new_herd_can_select_farm_without_default_context(self):
        with Form(self.env['mdv.agri.herd']) as herd_form:
            herd_form.name = 'Farm Selection Test'
            herd_form.farm_id = self.farm
            herd_form.species_id = self.cattle
            herd = herd_form.save()

        self.assertEqual(herd.farm_id, self.farm)

    def test_closeout_only_for_count_by_head(self):
        self.assertEqual(self.flock.status, 'active')
        with self.assertRaises(UserError):
            self.herd.action_open_closeout()
        herd_action = self.env.ref('mdv_agriculture_suite.action_agri_herd')
        herd_form = self.env.ref('mdv_agriculture_suite.view_agri_herd_form')
        closeout_form = self.env.ref('mdv_agriculture_suite.view_agri_herd_closeout_form')
        self.assertEqual(herd_action.view_id, herd_form)
        self.assertLess(herd_form.priority, closeout_form.priority)
        self.assertEqual(
            herd_action.view_ids.filtered(lambda view: view.view_mode == 'form').view_id,
            herd_form,
        )
        action = self.flock.action_open_closeout()
        self.assertEqual(action['res_model'], 'mdv.agri.herd')
        self.assertEqual(action['res_id'], self.flock.id)
        closeout_view = self.env.ref('mdv_agriculture_suite.view_agri_herd_closeout_form')
        self.assertEqual(action['views'], [(closeout_view.id, 'form')])

    def test_batch_sales_update_flock_head_count(self):
        batch = self.env['mdv.agri.herd.closeout.batch'].create({
            'herd_id': self.flock.id,
            'animals_sold': 75,
            'price_per_animal': 20.0,
            'average_weight': 4.5,
        })
        self.assertEqual(self.flock.current_count, 925)
        batch.animals_sold = 100
        self.assertEqual(self.flock.current_count, 900)
        batch.unlink()
        self.assertEqual(self.flock.current_count, 1000)
        with self.assertRaises(ValidationError):
            self.env['mdv.agri.herd.closeout.batch'].create({
                'herd_id': self.flock.id,
                'animals_sold': 1001,
                'price_per_animal': 20.0,
                'average_weight': 4.5,
            })

    def test_flock_closeout_creates_invoice_and_can_reset(self):
        sales_product = self.env['product.product'].create({
            'name': 'Test Live Chickens', 'type': 'consu', 'is_storable': True, 'sale_ok': True,
        })
        self.flock.write({
            'closeout_customer_id': self.customer.id,
            'closeout_product_id': sales_product.id,
            'closeout_culls': 20,
            'closeout_leftover_feed': 30.5,
            'closeout_batch_ids': [
                Command.create({
                    'date': self.today - timedelta(days=2),
                    'animals_sold': 480,
                    'price_per_animal': 25.0,
                    'average_weight': 4.5,
                }),
                Command.create({
                    'date': self.today - timedelta(days=1),
                    'animals_sold': 500,
                    'price_per_animal': 23.0,
                    'average_weight': 4.8,
                }),
            ],
        })
        self.assertEqual(self.flock.closeout_animals_sold, 980)
        self.assertEqual(self.flock.current_count, 20)
        action = self.flock.action_close_and_create_invoice()
        invoice = self.env['account.move'].browse(action['res_id'])

        self.assertEqual(invoice.move_type, 'out_invoice')
        self.assertEqual(invoice.invoice_date, self.today)
        self.assertEqual(invoice.partner_id, self.customer)
        self.assertEqual(len(invoice.invoice_line_ids), 2)
        self.assertEqual(invoice.invoice_line_ids.mapped('quantity'), [480, 500])
        self.assertEqual(invoice.invoice_line_ids.mapped('price_unit'), [25.0, 23.0])
        self.assertEqual(invoice.invoice_line_ids.mapped('product_id'), sales_product)
        self.assertEqual(invoice.invoice_line_ids.mapped('name'), [sales_product.display_name] * 2)
        self.assertFalse(self.env['product.product'].search([
            ('name', '=', '%s-%s' % (self.today - timedelta(days=2), self.flock.name)),
            ('type', '=', 'service'),
        ]))
        self.assertEqual(self.flock.status, 'closed')
        self.assertEqual(self.flock.current_count, 0)
        self.assertEqual(self.flock.closeout_mortality_id.count, 20)
        closeout_view = self.env.ref('mdv_agriculture_suite.view_agri_herd_closeout_form')
        closeout_action = self.flock.action_open_closeout()
        self.assertEqual(closeout_action['res_id'], self.flock.id)
        self.assertEqual(closeout_action['views'], [(closeout_view.id, 'form')])
        animal_sales_action = self.env.ref('mdv_agriculture_suite.action_agri_animal_sale')
        animal_sales_menu = self.env.ref('mdv_agriculture_suite.menu_agri_animal_sale')
        self.assertEqual(animal_sales_action.res_model, 'mdv.agri.animal.sale')
        self.assertEqual(animal_sales_menu.parent_id, self.env.ref('mdv_agriculture_suite.menu_agri_livestock_top'))
        invoice_action = self.flock.action_view_closeout_invoice()
        self.assertEqual(invoice_action['res_model'], 'account.move')
        self.assertEqual(invoice_action['res_id'], invoice.id)
        with self.assertRaises(UserError):
            self.flock.closeout_batch_ids[0].write({'price_per_animal': 30.0})
        with self.assertRaises(UserError):
            self.flock.write({'name': 'Edited after closeout'})

        self.flock.action_reset_closeout()
        self.assertEqual(self.flock.status, 'active')
        self.assertEqual(self.flock.current_count, 20)
        self.assertEqual(self.flock.sold_count, 0)
        self.assertFalse(self.flock.closeout_invoice_id)
        self.assertFalse(self.flock.closeout_mortality_id)
        self.assertEqual(self.flock.closeout_batch_ids.mapped('animals_sold'), [480, 500])
        self.assertEqual(self.flock.closeout_leftover_feed, 30.5)

    def test_flock_closeout_requires_a_saleable_product(self):
        self.flock.write({
            'closeout_customer_id': self.customer.id,
            'closeout_batch_ids': [Command.create({
                'animals_sold': 10, 'price_per_animal': 25.0, 'average_weight': 4.5,
            })],
        })
        self.flock.closeout_culls = self.flock.current_count

        with self.assertRaises(UserError):
            self.flock.action_close_and_create_invoice()
        self.flock.closeout_product_id = self.env['product.product'].create({
            'name': 'Unsaleable Product', 'type': 'service', 'sale_ok': False,
        })
        with self.assertRaises(UserError):
            self.flock.action_close_and_create_invoice()
        self.assertEqual(self.flock.status, 'active')

    def test_individual_animal_sale_creates_invoice_and_marks_animals_sold(self):
        second_herd = self.env['mdv.agri.herd'].create({
            'name': 'Second Dairy Herd', 'farm_id': self.farm.id, 'species_id': self.cattle.id,
            'herd_type': 'dairy',
        })
        other_herd_animal = self.env['mdv.agri.animal'].create({
            'tag': 'T-103', 'name': 'Fern', 'species_id': self.cattle.id, 'sex': 'female',
            'herd_id': second_herd.id,
        })
        single_animal = self.env['mdv.agri.animal'].create({
            'tag': 'T-104', 'name': 'Iris', 'species_id': self.cattle.id, 'sex': 'female',
            'herd_id': self.herd.id,
        })
        sale_date = self.today - timedelta(days=1)
        sale = self.env['mdv.agri.animal.sale'].create({
            'date': sale_date,
            'partner_id': self.customer.id,
            'income_account_id': self.animal_sales_account.id,
            'line_ids': [
                Command.create({
                    'description': 'Dairy cows',
                    'animal_ids': [Command.set([self.cow.id, self.cow2.id, other_herd_animal.id])],
                    'price_per_animal': 750.0,
                }),
                Command.create({
                    'description': 'Breeding heifer',
                    'animal_ids': [Command.set([single_animal.id])],
                    'price_per_animal': 900.0,
                }),
            ],
        })

        action = sale.action_create_invoice()
        invoice = self.env['account.move'].browse(action['res_id'])
        lines = invoice.invoice_line_ids
        self.assertEqual(sale.state, 'sold')
        self.assertEqual(sale.invoice_id, invoice)
        self.assertEqual(invoice.move_type, 'out_invoice')
        self.assertEqual(invoice.partner_id, self.customer)
        self.assertEqual(invoice.invoice_date, sale_date)
        self.assertEqual(lines.mapped('quantity'), [3.0, 1.0])
        self.assertEqual(lines.mapped('price_unit'), [750.0, 900.0])
        self.assertEqual(lines.mapped('account_id'), self.animal_sales_account)
        self.assertEqual(lines.mapped('name'), ['Dairy cows', 'Breeding heifer'])
        self.assertFalse(lines.mapped('product_id'))
        animals = self.cow | self.cow2 | other_herd_animal | single_animal
        self.assertEqual(animals.mapped('status'), ['sold'] * 4)
        self.assertEqual(animals.mapped('sale_id'), sale)
        self.assertEqual(animals.mapped('sale_line_id').mapped('sale_id'), sale)
        self.assertEqual(other_herd_animal.sale_herd_id, second_herd)
        self.assertEqual(other_herd_animal.sale_farm_id, self.farm)

        sale.action_reset_to_draft()
        self.assertEqual(sale.state, 'draft')
        self.assertFalse(sale.invoice_id)
        self.assertFalse(invoice.exists())
        self.assertEqual(animals.mapped('status'), ['active'] * 4)
        self.assertFalse(animals.mapped('sale_id'))
        self.assertFalse(animals.mapped('sale_line_id'))
        self.assertFalse(animals.mapped('sale_herd_id'))
        self.assertFalse(animals.mapped('sale_farm_id'))
        self.assertEqual(len(sale.line_ids), 2)

    def test_sheep_and_goats_sales_report_groups_sale_dimensions(self):
        goat_species = self.env.ref('mdv_agriculture_suite.species_goat')
        goat_herd = self.env['mdv.agri.herd'].create({
            'name': 'Sales Report Goat Herd', 'farm_id': self.farm.id, 'species_id': goat_species.id,
            'herd_type': 'small_ruminant',
        })
        dam = self.env['mdv.agri.animal'].create({
            'tag': 'G-SALE-DAM', 'name': 'Sales Dam', 'species_id': goat_species.id,
            'sex': 'female', 'herd_id': goat_herd.id,
        })
        sire = self.env['mdv.agri.animal'].create({
            'tag': 'G-SALE-SIRE', 'name': 'Sales Sire', 'species_id': goat_species.id,
            'sex': 'male', 'herd_id': goat_herd.id,
        })
        kid = self.env['mdv.agri.animal'].create({
            'tag': 'G-SALE-KID', 'name': 'Sales Kid', 'species_id': goat_species.id,
            'sex': 'female', 'herd_id': goat_herd.id, 'dam_id': dam.id, 'sire_id': sire.id,
        })
        sale_date = self.today - timedelta(days=3)
        sale = self.env['mdv.agri.animal.sale'].create({
            'date': sale_date,
            'partner_id': self.customer.id,
            'income_account_id': self.animal_sales_account.id,
            'line_ids': [Command.create({
                'description': 'Breeding goat',
                'animal_ids': [Command.set([kid.id])],
                'price_per_animal': 825.0,
            })],
        })
        sale.action_create_invoice()
        kid.write({
            'sale_line_id': False,
            'sale_herd_id': False,
            'sale_farm_id': False,
        })
        self.env['mdv.agri.animal.sale.report']._backfill_existing_sales()
        self.env.flush_all()

        report = self.env['mdv.agri.animal.sale.report'].search([
            ('sale_id', '=', sale.id),
            ('animal_id', '=', kid.id),
        ])
        self.assertEqual(len(report), 1)
        self.assertEqual(report.date, sale_date)
        self.assertEqual(report.partner_id, self.customer)
        self.assertEqual(report.description, 'Breeding goat')
        self.assertEqual(report.herd_id, goat_herd)
        self.assertEqual(report.farm_id, self.farm)
        self.assertEqual(report.dam_id, dam)
        self.assertEqual(report.sire_id, sire)
        self.assertEqual(report.animal_count, 1)
        self.assertEqual(report.price_per_animal, 825.0)
        self.assertEqual(report.revenue, 825.0)

        sale.action_reset_to_draft()
        self.env.flush_all()
        self.assertFalse(self.env['mdv.agri.animal.sale.report'].search_count([
            ('sale_id', '=', sale.id),
        ]))

    def test_individual_animal_sale_rejects_animals_already_sold(self):
        self.cow.status = 'sold'
        sale = self.env['mdv.agri.animal.sale'].create({
            'partner_id': self.customer.id,
            'income_account_id': self.animal_sales_account.id,
            'line_ids': [Command.create({
                'description': 'Dairy cow',
                'animal_ids': [Command.set([self.cow.id])],
                'price_per_animal': 750.0,
            })],
        })

        with self.assertRaises(UserError):
            sale.action_create_invoice()

    def test_individual_animal_sale_cannot_reset_posted_invoice(self):
        sale = self.env['mdv.agri.animal.sale'].create({
            'partner_id': self.customer.id,
            'income_account_id': self.animal_sales_account.id,
            'line_ids': [Command.create({
                'description': 'Dairy cow',
                'animal_ids': [Command.set([self.cow.id])],
                'price_per_animal': 750.0,
            })],
        })
        sale.action_create_invoice()
        sale.invoice_id.action_post()

        with self.assertRaises(UserError):
            sale.action_reset_to_draft()
        self.assertEqual(sale.state, 'sold')
        self.assertEqual(self.cow.status, 'sold')

    def test_flock_mortality(self):
        self.env['mdv.agri.mortality'].create({'herd_id': self.flock.id, 'count': 12, 'cause': 'disease'})
        self.assertEqual(self.flock.current_count, 988)
        self.assertAlmostEqual(self.flock.mortality_pct, 1.2)
        with self.assertRaises(ValidationError):
            self.env['mdv.agri.mortality'].create({'herd_id': self.flock.id, 'count': 2000})

    def test_animal_mortality_marks_dead(self):
        self.env['mdv.agri.mortality'].create({'herd_id': self.herd.id, 'animal_id': self.cow2.id, 'cause': 'injury'})
        self.assertEqual(self.cow2.status, 'dead')
        self.assertEqual(self.herd.current_count, 1)

    def test_parent_constraints(self):
        with self.assertRaises(ValidationError):
            self.cow2.dam_id = self.bull
        with self.assertRaises(ValidationError):
            self.cow2.sire_id = self.cow
        goat = self.env['mdv.agri.animal'].create({'tag': 'G-1', 'species_id': self.env.ref(
            'mdv_agriculture_suite.species_goat').id, 'sex': 'female'})
        with self.assertRaises(ValidationError):
            goat.dam_id = self.cow

    @mute_logger('odoo.sql_db')
    def test_ear_tag_unique(self):
        with self.assertRaises(IntegrityError):
            self.env['mdv.agri.animal'].create({'tag': 'T-101', 'species_id': self.cattle.id})
            self.env.flush_all()

    def test_breeding_dates_and_pregnancy(self):
        service = self.today - timedelta(days=40)
        breeding = self.env['mdv.agri.breeding'].create({'animal_id': self.cow2.id, 'date': service,
                                                         'sire_id': self.bull.id})
        self.assertTrue(breeding.name.startswith('BR/'))
        self.assertEqual(breeding.expected_birth_date, service + timedelta(days=283))
        self.assertEqual(breeding.pregnancy_check_date, service + timedelta(days=35))
        self.assertEqual(self.cow2.reproductive_status, 'inseminated')
        breeding.action_confirm_pregnant()
        self.assertEqual(self.cow2.reproductive_status, 'pregnant')
        self.assertEqual(self.cow2.expected_birth_date, breeding.expected_birth_date)

    def test_breeding_on_male_refused(self):
        with self.assertRaises(ValidationError):
            self.env['mdv.agri.breeding'].create({'animal_id': self.bull.id})

    def test_register_birth(self):
        self.company.mdv_agri_imperial_units = True
        breeding = self.env['mdv.agri.breeding'].create({'animal_id': self.cow2.id, 'sire_id': self.bull.id,
                                                         'date': self.today - timedelta(days=280)})
        breeding.action_confirm_pregnant()
        action = breeding.action_register_birth()
        wizard = self.env['mdv.agri.birth.wizard'].with_context(action['context']).create({
            'line_ids': [Command.create({'tag': 'T-301', 'sex': 'female', 'weight_lb': 40 * 2.2046226218})]})
        wizard.action_register()
        calf = self.env['mdv.agri.animal'].search([('tag', '=', 'T-301')])
        self.assertEqual(calf.dam_id, self.cow2)
        self.assertEqual(calf.sire_id, self.bull)
        self.assertEqual(calf.herd_id, self.herd)
        self.assertEqual(calf.weight_kg, 40)
        self.assertEqual(breeding.state, 'delivered')
        self.assertEqual(self.cow2.lactation_status, 'lactating')
        self.assertEqual(self.cow2.reproductive_status, 'open')
        self.assertIn(calf, self.cow2.offspring_ids)

    def test_lambing_analysis_metrics(self):
        goat_species = self.env.ref('mdv_agriculture_suite.species_goat')
        goat_herd = self.env['mdv.agri.herd'].create({
            'name': 'Test Goat Herd', 'farm_id': self.farm.id, 'species_id': goat_species.id,
            'herd_type': 'small_ruminant',
        })
        dams = self.env['mdv.agri.animal'].create([
            {'tag': 'G-DAM-1', 'name': 'Test Doe 1', 'species_id': goat_species.id,
             'sex': 'female', 'herd_id': goat_herd.id},
            {'tag': 'G-DAM-2', 'name': 'Test Doe 2', 'species_id': goat_species.id,
             'sex': 'female', 'herd_id': goat_herd.id},
        ])
        sire = self.env['mdv.agri.animal'].create({
            'tag': 'G-SIRE', 'name': 'Test Buck', 'species_id': goat_species.id,
            'sex': 'male', 'herd_id': goat_herd.id,
        })
        triplet_breeding = self.env['mdv.agri.breeding'].create({
            'animal_id': dams[0].id, 'sire_id': sire.id, 'date': self.today - timedelta(days=300),
        })
        triplet_breeding._register_birth(self.today - timedelta(days=150), [
            {'tag': 'G-KID-1', 'sex': 'female', 'weight_kg': 2.0},
            {'tag': 'G-KID-2', 'sex': 'male', 'weight_kg': 3.0},
            {'tag': 'G-KID-3', 'sex': 'female', 'weight_kg': 4.0},
        ])
        quadruplet_breeding = self.env['mdv.agri.breeding'].create({
            'animal_id': dams[1].id, 'sire_id': sire.id, 'date': self.today - timedelta(days=150),
        })
        quadruplet_breeding._register_birth(self.today, [
            {'tag': 'G-KID-4', 'sex': 'female', 'weight_kg': 2.0},
            {'tag': 'G-KID-5', 'sex': 'male', 'weight_kg': 3.0},
            {'tag': 'G-KID-6', 'sex': 'female', 'weight_kg': 4.0},
            {'tag': 'G-KID-7', 'sex': 'male', 'weight_kg': 5.0},
        ])

        self.env.flush_all()
        report_lines = self.env['mdv.agri.lambing.report'].search([
            ('breeding_id', 'in', (triplet_breeding | quadruplet_breeding).ids),
        ])
        self.assertEqual(len(report_lines), 7)
        self.assertEqual(set(report_lines.mapped('sire_id').ids), {sire.id})
        self.assertEqual(set(report_lines.mapped('herd_id').ids), {goat_herd.id})
        triplet_lines = report_lines.filtered(lambda line: line.breeding_id == triplet_breeding)
        quadruplet_lines = report_lines.filtered(lambda line: line.breeding_id == quadruplet_breeding)
        self.assertEqual(sum(triplet_lines.mapped('kid_count')), 3)
        self.assertEqual(sum(quadruplet_lines.mapped('kid_count')), 4)
        self.assertAlmostEqual(sum(triplet_lines.mapped('birth_weight_kg')) / len(triplet_lines), 3.0)
        self.assertAlmostEqual(sum(quadruplet_lines.mapped('birth_weight_kg')) / len(quadruplet_lines), 3.5)
        self.assertEqual(set(triplet_lines.mapped('dam_id').ids), {dams[0].id})
        self.assertEqual(set(quadruplet_lines.mapped('dam_id').ids), {dams[1].id})

    def test_animal_health_analysis_includes_mortality_and_vet_cost(self):
        goat_species = self.env.ref('mdv_agriculture_suite.species_goat')
        goat_herd = self.env['mdv.agri.herd'].create({
            'name': 'Health Analysis Goat Herd', 'farm_id': self.farm.id, 'species_id': goat_species.id,
            'herd_type': 'small_ruminant',
        })
        goat = self.env['mdv.agri.animal'].create({
            'tag': 'G-HEALTH-1', 'name': 'Health Analysis Goat', 'species_id': goat_species.id,
            'sex': 'female', 'herd_id': goat_herd.id,
        })
        treatment = self.env['mdv.agri.vet.treatment'].create({'animal_id': goat.id, 'vet_fee': 42.0})
        treatment.action_done()
        self.env['mdv.agri.mortality'].create({
            'herd_id': goat_herd.id, 'animal_id': goat.id, 'count': 1, 'cause': 'disease',
        })
        self.env.flush_all()

        events = self.env['mdv.agri.animal.health.report'].search([('animal_id', '=', goat.id)])
        vet_event = events.filtered(lambda event: event.event_type == 'vet')
        mortality_event = events.filtered(lambda event: event.event_type == 'mortality')
        self.assertEqual(len(vet_event), 1)
        self.assertEqual(vet_event.vet_cost, 42.0)
        self.assertEqual(vet_event.mortality_count, 0)
        self.assertEqual(len(mortality_event), 1)
        self.assertEqual(mortality_event.mortality_count, 1)
        self.assertEqual(mortality_event.vet_cost, 0.0)
        self.assertEqual(mortality_event.mortality_cause, 'disease')

    def test_broiler_analysis_metrics_and_cull_fcr(self):
        broiler_herd = self.env['mdv.agri.herd'].create({
            'name': 'Test Broiler Flock', 'farm_id': self.farm.id, 'species_id': self.poultry.id,
            'herd_type': 'broilers', 'is_flock': True, 'initial_count': 100,
            'placement_date': self.today - timedelta(days=50), 'closeout_customer_id': self.customer.id,
            'closeout_product_id': self.env['product.product'].create({
                'name': 'Test Broiler Sales', 'type': 'service', 'sale_ok': True,
            }).id,
            'closeout_batch_ids': [
                Command.create({
                    'date': self.today - timedelta(days=1), 'animals_sold': 10,
                    'price_per_animal': 4.0, 'average_weight': 5.0,
                }),
                Command.create({
                    'date': self.today, 'animals_sold': 10,
                    'price_per_animal': 5.0, 'average_weight': 6.0,
                }),
            ],
        })
        self.env['mdv.agri.mortality'].create({
            'herd_id': broiler_herd.id, 'count': 5, 'cause': 'disease',
        })
        self.env['mdv.agri.vet.treatment'].create({
            'herd_id': broiler_herd.id, 'vet_fee': 42.0,
        }).action_done()
        self.env['mdv.agri.feed.log'].create({
            'herd_id': broiler_herd.id, 'product_id': self.feed.id,
            'date': self.today, 'quantity': 1000.0,
        }).action_done()
        broiler_herd.closeout_culls = broiler_herd.current_count
        broiler_herd.action_close_and_create_invoice()
        self.env.flush_all()

        report = self.env['mdv.agri.broiler.report'].browse(broiler_herd.id)
        self.assertEqual(report.mortality_count, 80)
        self.assertEqual(report.sold_count, 20)
        self.assertAlmostEqual(report.price_per_bird, 4.5)
        self.assertAlmostEqual(report.average_weight_lb, 5.5)
        self.assertAlmostEqual(report.income, 90.0)
        self.assertAlmostEqual(report.total_expenses, 442.0)
        self.assertAlmostEqual(report.cost_per_bird, 22.1)
        self.assertAlmostEqual(report.profit_per_bird, -17.6)
        self.assertAlmostEqual(report.feed_consumed_lb, 2204.6226218, places=2)
        self.assertAlmostEqual(report.feed_cost, 400.0)
        self.assertAlmostEqual(report.vet_cost, 42.0)
        self.assertAlmostEqual(report.cull_live_weight_lb, 412.5)
        self.assertAlmostEqual(report.live_weight_gained_lb, 512.5)
        self.assertAlmostEqual(report.feed_conversion_rate, 2204.6226218 / 512.5, places=3)

    def test_feed_consumption_pounds_only_converts_weight_units(self):
        weight_feed = self.env['mdv.agri.feed.log'].create({
            'herd_id': self.flock.id, 'product_id': self.feed.id, 'quantity': 10.0,
        })
        other_unit_feed = self.env['mdv.agri.feed.log'].create({
            'herd_id': self.flock.id, 'product_id': self.eggs.id, 'quantity': 10.0,
        })

        self.assertAlmostEqual(weight_feed.quantity_lb, 22.046226218, places=3)
        self.assertEqual(other_unit_feed.quantity_lb, 0.0)

    def test_semen_straw_is_consumed(self):
        straw = self.env['product.product'].create({'name': 'Straw', 'type': 'consu', 'is_storable': True})
        self.env['stock.quant']._update_available_quantity(straw, self.stock_loc, 3)
        breeding = self.env['mdv.agri.breeding'].create({'animal_id': self.cow.id, 'semen_product_id': straw.id})
        self.assertEqual(breeding.move_id.state, 'done')
        self.assertAlmostEqual(self._qty(straw), 2)

    def test_vet_treatment_consumes_medicine_and_costs(self):
        treat = self.env['mdv.agri.vet.treatment'].create({
            'animal_id': self.cow.id, 'diagnosis': 'Mastitis', 'vet_fee': 60.0, 'withdrawal_days': 4,
            'medicine_line_ids': [Command.create({'product_id': self.drug.id, 'quantity': 3})]})
        self.assertEqual(treat.herd_id, self.herd)
        treat.action_done()
        self.assertAlmostEqual(self._qty(self.drug), 17)
        self.assertAlmostEqual(treat.total_cost, 75.0)
        self.assertAlmostEqual(self.herd.vet_cost, 75.0)
        self.assertEqual(treat.withdrawal_until, self.today + timedelta(days=4))
        self.assertEqual(self.cow.withdrawal_until, self.today + timedelta(days=4))

    def test_vet_bill(self):
        self.herd.action_create_analytic_account()
        vet = self.env['res.partner'].create({'name': 'Vet'})
        treat = self.env['mdv.agri.vet.treatment'].create({'herd_id': self.herd.id, 'vet_partner_id': vet.id,
                                                           'vet_fee': 120.0})
        treat.action_done()
        treat.action_create_bill()
        bill = treat.bill_id
        self.assertEqual(bill.move_type, 'in_invoice')
        self.assertAlmostEqual(bill.amount_untaxed, 120.0)
        self.assertEqual(bill.invoice_line_ids.analytic_distribution,
                         {str(self.herd.analytic_account_id.id): 100})

    def test_milk_in_withdrawal_is_discarded(self):
        treat = self.env['mdv.agri.vet.treatment'].create({'animal_id': self.cow.id, 'withdrawal_days': 3})
        treat.action_done()
        MilkLog = self.env['mdv.agri.milk.log']
        bad = MilkLog.create({'animal_id': self.cow.id, 'quantity_l': 12, 'session': 'am'})
        good = MilkLog.create({'animal_id': self.cow.id, 'quantity_l': 11, 'session': 'am',
                               'date': self.today + timedelta(days=5)})
        before = MilkLog.create({'animal_id': self.cow.id, 'quantity_l': 13, 'session': 'pm',
                                 'date': self.today - timedelta(days=2)})
        self.assertFalse(before.discarded, 'milk from before the treatment stays in the tank')
        self.assertTrue(bad.in_withdrawal and bad.discarded)
        self.assertFalse(good.discarded)
        self.assertEqual(bad.herd_id, self.herd)

    def test_milk_post_to_stock(self):
        MilkLog = self.env['mdv.agri.milk.log']
        logs = MilkLog.create([
            {'animal_id': self.cow.id, 'quantity_l': 14, 'session': 'am'},
            {'animal_id': self.cow.id, 'quantity_l': 12, 'session': 'pm'},
            {'animal_id': self.cow2.id, 'quantity_l': 9, 'session': 'am', 'discarded': True},
        ])
        logs.action_post_to_stock()
        self.assertAlmostEqual(self._qty(self.milk), 26)
        self.assertEqual(logs.filtered('posted').mapped('quantity_l'), [14, 12])
        with self.assertRaises(UserError):
            logs.action_post_to_stock()
        self.assertAlmostEqual(self.herd.milk_7d, 26)
        self.assertAlmostEqual(self.cow.milk_7d, 26)

    def test_milk_session_unique_per_animal(self):
        MilkLog = self.env['mdv.agri.milk.log']
        MilkLog.create({'animal_id': self.cow.id, 'quantity_l': 14, 'session': 'am'})
        with self.assertRaises(ValidationError):
            MilkLog.create({'animal_id': self.cow.id, 'quantity_l': 10, 'session': 'am'})

    def test_egg_production_and_stock(self):
        log = self.env['mdv.agri.egg.log'].create({'herd_id': self.flock.id, 'eggs_collected': 900,
                                                   'eggs_broken': 15})
        self.assertEqual(log.birds_count, 1000)
        self.assertEqual(log.eggs_saleable, 885)
        self.assertAlmostEqual(log.lay_rate_pct, 90.0)
        log.action_post_to_stock()
        self.assertAlmostEqual(self._qty(self.eggs), 885)
        self.assertAlmostEqual(self.flock.lay_rate_7d, 90.0)
        with self.assertRaises(ValidationError):
            self.env['mdv.agri.egg.log'].create({'herd_id': self.flock.id, 'eggs_collected': 10, 'eggs_broken': 20,
                                                 'date': self.today - timedelta(days=1)})

    def test_daily_ration_feed(self):
        before = self._qty(self.feed)
        logs = self.herd.action_record_daily_feed()
        self.assertEqual(len(logs), 1)
        self.assertAlmostEqual(logs.quantity, 16.0)
        self.assertEqual(logs.state, 'done')
        self.assertAlmostEqual(self._qty(self.feed), before - 16)
        self.assertAlmostEqual(self.herd.feed_cost, 16 * 0.4)
        with self.assertRaises(UserError):
            self.herd.action_record_daily_feed()

    def test_feed_purchase_adds_stock_updates_cost_and_creates_bill(self):
        billing_date = self.today - timedelta(days=1)
        delivered_date = self.today - timedelta(days=2)
        purchase = self.env['mdv.agri.feed.purchase'].create({
            'vendor_id': self.vendor.id,
            'invoice_number': 'FEED-1042',
            'billing_date': billing_date,
            'delivered_date': delivered_date,
            'company_id': self.company.id,
            'line_ids': [Command.create({
                'herd_id': self.flock.id,
                'product_id': self.feed.id,
                'quantity': 125.0,
                'unit_price': 0.75,
            })],
        })
        feed_bin = self.env['stock.location'].create({
            'name': 'Test Flock Feed Bin', 'location_id': self.stock_loc.id,
            'usage': 'internal', 'company_id': self.company.id,
        })
        self.flock.feed_location_id = feed_bin

        action = purchase.action_record_purchase()
        order = self.env['purchase.order'].browse(action['res_id'])
        bill = purchase.bill_id
        line = purchase.line_ids
        cost_line = self.env['mdv.agri.cost.line'].search([
            ('herd_id', '=', self.flock.id), ('product_id', '=', self.feed.id),
            ('date', '=', delivered_date),
        ], limit=1)

        self.assertEqual(purchase.state, 'recorded')
        self.assertEqual(purchase.purchase_order_id, order)
        self.assertEqual(order.state, 'purchase')
        self.assertEqual(order.partner_ref, 'FEED-1042')
        self.assertEqual(order.order_line.product_id, self.feed)
        self.assertEqual(order.order_line.product_qty, 125.0)
        self.assertEqual(order.order_line.location_final_id, feed_bin)
        self.assertTrue(order.picking_ids)
        self.assertTrue(all(picking.state == 'done' for picking in order.picking_ids))
        self.assertEqual(order.picking_ids.move_ids.location_dest_id, feed_bin)
        self.assertIn(bill, order.invoice_ids)
        self.assertEqual(purchase.bill_id, bill)
        self.assertEqual(bill.move_type, 'in_invoice')
        self.assertEqual(bill.partner_id, self.vendor)
        self.assertEqual(bill.invoice_date, billing_date)
        self.assertEqual(bill.ref, 'FEED-1042')
        self.assertEqual(bill.invoice_line_ids.product_id, self.feed)
        self.assertEqual(bill.invoice_line_ids.quantity, 125.0)
        self.assertEqual(bill.invoice_line_ids.price_unit, 0.75)
        self.assertAlmostEqual(self._qty(self.feed, feed_bin), 125.0)
        self.assertAlmostEqual(self.feed.standard_price, 0.75)
        self.assertEqual(line.herd_id, self.flock)
        self.assertEqual(line.delivered_date, delivered_date)
        self.assertEqual(cost_line.herd_id, self.flock)
        self.assertEqual(cost_line.date, delivered_date)
        self.assertAlmostEqual(cost_line.unit_cost, 0.75)
        self.assertAlmostEqual(cost_line.amount, 93.75)
        self.assertIn(line, self.flock.feed_purchase_line_ids)

        consume_action = line.action_open_consumption_wizard()
        self.assertEqual(consume_action['res_model'], 'mdv.agri.feed.consume.wizard')
        herd_consume_action = line.with_context(return_to_herd_form=True).action_open_consumption_wizard()
        self.assertTrue(herd_consume_action['context']['default_return_to_herd_form'])
        wizard = self.env['mdv.agri.feed.consume.wizard'].create({
            'feed_purchase_line_id': line.id, 'quantity': 25.0,
        })
        consume_result = wizard.action_consume()
        self.assertEqual(consume_result['params']['next']['res_id'], purchase.id)
        self.assertEqual(
            consume_result['params']['next']['views'],
            [(self.env.ref('mdv_agriculture_suite.view_agri_feed_purchase_form').id, 'form')],
        )
        consumption = line.consumption_ids
        self.assertEqual(consumption.state, 'done')
        self.assertEqual(line.consumed_quantity, 25.0)
        self.assertEqual(line.remaining_quantity, 100.0)
        self.assertAlmostEqual(self._qty(self.feed, feed_bin), 100.0)
        with self.assertRaises(ValidationError):
            self.env['mdv.agri.feed.consume.wizard'].create({
                'feed_purchase_line_id': line.id, 'quantity': 101.0,
            })

        self.feed.standard_price = 1.25
        self.assertAlmostEqual(line.unit_price, 0.75)
        with self.assertRaises(UserError):
            line.unit_price = 1.0

    def test_feed_per_litre(self):
        self.herd.action_record_daily_feed()
        self.env['mdv.agri.milk.log'].create({'animal_id': self.cow.id, 'quantity_l': 32, 'session': 'day'})
        self.assertAlmostEqual(self.herd.feed_per_litre, 0.5)

    def test_vaccination_schedule_plans_due_doses(self):
        sched = self.env['mdv.agri.vaccination.schedule'].create({
            'name': 'ND booster', 'species_id': self.poultry.id, 'herd_type': 'layers', 'product_id': self.vaccine.id,
            'first_age_days': 7, 'repeat_days': 60, 'lead_days': 14})
        created = sched._generate_due(self.today).filtered(lambda t: t.herd_id == self.flock)
        self.assertEqual(len(created), 1)
        self.assertEqual(created.herd_id, self.flock)
        self.assertEqual(created.date, self.today, 'an overdue first dose is planned for today')
        self.assertEqual(created.medicine_line_ids.quantity, 1000)
        mine = lambda recs: recs.filtered(lambda t: t.herd_id == self.flock)  # noqa: E731
        self.assertFalse(mine(sched._generate_due(self.today)), 'no duplicate while one is planned')
        created.action_done()
        self.assertFalse(mine(sched._generate_due(self.today)), 'next dose is 60 days away')
        nxt = mine(sched._generate_due(self.today + timedelta(days=50)))
        self.assertEqual(nxt.date, self.today + timedelta(days=60))

    def test_vaccination_for_individual_animals(self):
        sched = self.env['mdv.agri.vaccination.schedule'].create({
            'name': 'Clostridial', 'species_id': self.cattle.id, 'first_age_days': 90, 'repeat_days': 365})
        created = sched._generate_due(self.today).filtered(lambda t: t.animal_id in (self.cow | self.cow2 | self.bull))
        self.assertEqual(set(created.mapped('animal_id').ids), {self.cow.id, self.cow2.id}, 'the bull has no birth date')
        self.assertTrue(all(t.treatment_type == 'vaccination' for t in created))

    def test_weight_gain(self):
        self.cow.weight_log_ids = [Command.create({'date': self.today - timedelta(days=10), 'weight_kg': 600}),
                                   Command.create({'date': self.today, 'weight_kg': 610})]
        self.assertEqual(self.cow.weight_kg, 610)

    def test_livestock_weight_conversion(self):
        weight = self.env['mdv.agri.animal.weight'].create({
            'animal_id': self.cow.id, 'date': self.today, 'weight_kg': 500.0,
        })
        self.assertAlmostEqual(weight.weight_lb, 1102.31, places=2)
        weight.weight_lb = 220.46226218
        self.assertAlmostEqual(weight.weight_kg, 100.0, places=2)

    def test_animal_weight_display_uses_company_units(self):
        self.cow.weight_log_ids = [Command.create({'date': self.today, 'weight_kg': 100.0})]
        self.assertEqual(self.cow.weight_display, '100.0 kg')
        self.company.mdv_agri_imperial_units = True
        self.assertEqual(self.cow.weight_display, '220.5 lb')

    def test_milk_volume_conversion(self):
        log = self.env['mdv.agri.milk.log'].create({
            'animal_id': self.cow.id, 'date': self.today, 'session': 'am', 'quantity_l': 3.785411784,
        })
        self.assertAlmostEqual(log.quantity_us_gal, 1.0, places=6)
        log.quantity_us_gal = 2.0
        self.assertAlmostEqual(log.quantity_l, 7.570823568, places=6)
