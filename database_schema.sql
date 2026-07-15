-- ============================================================
-- ICN - Sistema de Servicios de Enfermería a Domicilio
-- Esquema de Base de Datos v1.0
-- PostgreSQL 16+ (Supabase)
-- ============================================================
-- DECISIONES DE DISEÑO:
-- 1. Multi-tenant ready: organization_id en tablas principales
-- 2. Soft delete: deleted_at (nullable timestamp) en vez de borrado físico
-- 3. Patient siempre separado de Client
-- 4. Feriados unificados (corrige Bug #7)
-- 5. Datos bancarios cifrados (campos _encrypted + _last4)
-- 6. Permisos granulares por módulo y acción (corrige S-13/S-15)
-- 7. Auditoría: created_at, updated_at, created_by en todas las tablas
-- ============================================================

-- ========================
-- EXTENSIONES NECESARIAS
-- ========================
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "pgcrypto";

-- ========================
-- ENUMS
-- ========================
CREATE TYPE client_type AS ENUM ('empresa', 'persona_natural');
CREATE TYPE document_type AS ENUM ('dni', 'pasaporte', 'ruc');
CREATE TYPE gender AS ENUM ('masculino', 'femenino');
CREATE TYPE origin AS ENUM ('app', 'web', 'backoffice');
CREATE TYPE profession AS ENUM ('enfermera', 'tecnico');
CREATE TYPE service_level AS ENUM ('nivel_1', 'nivel_2', 'nivel_3');
CREATE TYPE shift_type AS ENUM (
  'manana', 'tarde', 'noche',
  'manana_tarde', 'manana_tarde_noche',
  'tarde_noche', 'noche_manana',
  'no_disponible'
);
CREATE TYPE order_status AS ENUM (
  'pendiente', 'pendiente_asignar_manualmente',
  'asignado', 'completado', 'cancelado', 'rechazado'
);
CREATE TYPE appointment_status AS ENUM (
  'pendiente', 'asignado', 'en_progreso', 'completado', 'cancelado'
);
CREATE TYPE notification_origin AS ENUM ('sistema', 'web');
CREATE TYPE notification_audience AS ENUM ('clientes', 'personal', 'todos');
CREATE TYPE notification_event_type AS ENUM (
  'nueva_orden', 'cancelacion_orden', 'servicio_aprobado',
  'servicio_finalizado', 'asignamiento_manual',
  'inicio_jornada', 'termino_jornada',
  'nuevo_servicio', 'recordatorio_cliente',
  'recordatorio_personal'
);
CREATE TYPE contact_lead_status AS ENUM ('nuevo', 'contactado', 'descartado');
CREATE TYPE voucher_type AS ENUM ('boleta', 'factura');
CREATE TYPE permission_section AS ENUM ('apps', 'web');
CREATE TYPE banner_audience AS ENUM ('web', 'app', 'ambos');

-- ========================
-- TABLA: organizations (multi-tenant)
-- ========================
CREATE TABLE organizations (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  name VARCHAR(255) NOT NULL,
  ruc VARCHAR(11),
  is_active BOOLEAN NOT NULL DEFAULT true,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Seed de ICN como organización por defecto
INSERT INTO organizations (id, name, ruc) VALUES
  ('00000000-0000-0000-0000-000000000001', 'ICN - Intensive Home Care', NULL);

-- ========================
-- TABLA: modules (catálogo fijo de permisos)
-- ========================
CREATE TABLE modules (
  id SERIAL PRIMARY KEY,
  code VARCHAR(50) NOT NULL UNIQUE,
  display_name VARCHAR(100) NOT NULL,
  section permission_section NOT NULL,
  sort_order INT NOT NULL DEFAULT 0
);

-- Seed de módulos (corrige S-13: Web ahora incluido)
INSERT INTO modules (code, display_name, section, sort_order) VALUES
  ('administradores', 'Administradores', 'apps', 1),
  ('clientes', 'Clientes', 'apps', 2),
  ('personal', 'Personal', 'apps', 3),
  ('servicios', 'Servicios', 'apps', 4),
  ('reportes', 'Reportes', 'apps', 5),
  ('sustancias', 'Sustancias', 'apps', 6),
  ('materiales', 'Materiales', 'apps', 7),
  ('ordenes_servicio', 'Órdenes de Servicio', 'apps', 8),
  ('feriados', 'Feriados', 'apps', 9),
  ('notificaciones', 'Notificaciones', 'apps', 10),
  ('banners', 'Banners', 'web', 11),
  ('historias', 'Historias', 'web', 12),
  ('servicios_web', 'Nuestros Servicios', 'web', 13),
  ('testimonios', 'Testimonios', 'web', 14),
  ('contacto', 'Formulario de Contacto', 'web', 15),
  ('terminos', 'Términos y Condiciones', 'web', 16),
  ('configuracion', 'Configuración', 'web', 17);

-- ========================
-- TABLA: admins (administradores del backoffice)
-- ========================
CREATE TABLE admins (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  email VARCHAR(255) NOT NULL,
  password_hash VARCHAR(255) NOT NULL,
  first_name VARCHAR(100) NOT NULL,
  last_name VARCHAR(100) NOT NULL,
  is_active BOOLEAN NOT NULL DEFAULT true,
  is_test_account BOOLEAN NOT NULL DEFAULT false,
  failed_login_attempts INT NOT NULL DEFAULT 0,
  locked_until TIMESTAMPTZ,
  last_login_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at TIMESTAMPTZ,
  UNIQUE(organization_id, email)
);

-- ========================
-- TABLA: admin_module_permissions (permisos granulares)
-- ========================
CREATE TABLE admin_module_permissions (
  id SERIAL PRIMARY KEY,
  admin_id UUID NOT NULL REFERENCES admins(id) ON DELETE CASCADE,
  module_id INT NOT NULL REFERENCES modules(id),
  can_view BOOLEAN NOT NULL DEFAULT false,
  can_create BOOLEAN NOT NULL DEFAULT false,
  can_edit BOOLEAN NOT NULL DEFAULT false,
  can_delete BOOLEAN NOT NULL DEFAULT false,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(admin_id, module_id)
);

-- ========================
-- TABLA: clients (clientes que solicitan servicios)
-- ========================
CREATE TABLE clients (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  client_type client_type NOT NULL,
  -- Campos comunes
  email VARCHAR(255) NOT NULL,
  password_hash VARCHAR(255),
  phone VARCHAR(20) NOT NULL,
  landline VARCHAR(20),
  address TEXT NOT NULL,
  address_reference TEXT,
  latitude DECIMAL(10, 8) NOT NULL,
  longitude DECIMAL(11, 8) NOT NULL,
  origin origin NOT NULL DEFAULT 'backoffice',
  is_active BOOLEAN NOT NULL DEFAULT true,
  consent_given BOOLEAN NOT NULL DEFAULT false,
  consent_given_at TIMESTAMPTZ,
  -- Campos Persona Natural
  document_type document_type,
  document_number VARCHAR(20),
  first_name VARCHAR(100),
  last_name VARCHAR(100),
  gender gender,
  birth_date DATE,
  -- Campos Empresa
  ruc VARCHAR(11),
  business_name VARCHAR(255),
  legal_rep_first_name VARCHAR(100),
  legal_rep_last_name VARCHAR(100),
  manager_first_name VARCHAR(100),
  manager_last_name VARCHAR(100),
  photo_url TEXT,
  -- Auditoría
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at TIMESTAMPTZ,
  created_by UUID REFERENCES admins(id),
  UNIQUE(organization_id, email)
);

-- Índices para búsqueda frecuente
CREATE INDEX idx_clients_org_type ON clients(organization_id, client_type) WHERE deleted_at IS NULL;
CREATE INDEX idx_clients_document ON clients(document_number) WHERE deleted_at IS NULL;
CREATE INDEX idx_clients_origin ON clients(origin) WHERE deleted_at IS NULL;

-- ========================
-- TABLA: patients (pacientes que reciben el servicio)
-- ========================
CREATE TABLE patients (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  client_id UUID NOT NULL REFERENCES clients(id),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  first_name VARCHAR(100) NOT NULL,
  last_name VARCHAR(100) NOT NULL,
  document_type document_type,
  document_number VARCHAR(20),
  phone VARCHAR(20),
  email VARCHAR(255),
  gender gender,
  birth_date DATE,
  address TEXT,
  address_reference TEXT,
  latitude DECIMAL(10, 8),
  longitude DECIMAL(11, 8),
  notes TEXT,
  is_active BOOLEAN NOT NULL DEFAULT true,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at TIMESTAMPTZ
);

CREATE INDEX idx_patients_client ON patients(client_id) WHERE deleted_at IS NULL;

-- ========================
-- TABLA: staff (personal de enfermería/técnico)
-- ========================
CREATE TABLE staff (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  profession profession NOT NULL,
  document_type document_type NOT NULL,
  document_number VARCHAR(20) NOT NULL,
  first_name VARCHAR(100) NOT NULL,
  last_name VARCHAR(100) NOT NULL,
  address TEXT,
  address_reference TEXT,
  gender gender NOT NULL,
  birth_date DATE NOT NULL,
  phone VARCHAR(20) NOT NULL,
  email VARCHAR(255) NOT NULL,
  password_hash VARCHAR(255),
  work_experience TEXT,
  education TEXT,
  cv_file_url TEXT,
  photo_url TEXT,
  levels service_level[] NOT NULL DEFAULT '{}',
  origin origin NOT NULL DEFAULT 'backoffice',
  is_active BOOLEAN NOT NULL DEFAULT true,
  consent_given BOOLEAN NOT NULL DEFAULT false,
  consent_given_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at TIMESTAMPTZ,
  created_by UUID REFERENCES admins(id),
  UNIQUE(organization_id, email),
  UNIQUE(organization_id, document_number)
);

CREATE INDEX idx_staff_org_profession ON staff(organization_id, profession) WHERE deleted_at IS NULL;
CREATE INDEX idx_staff_levels ON staff USING GIN(levels) WHERE deleted_at IS NULL;

-- ========================
-- TABLA: staff_bank_accounts (datos bancarios cifrados - corrige S-10)
-- ========================
CREATE TABLE staff_bank_accounts (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  staff_id UUID NOT NULL REFERENCES staff(id) ON DELETE CASCADE UNIQUE,
  bank_name VARCHAR(100) NOT NULL,
  account_number_encrypted TEXT NOT NULL,
  account_number_last4 VARCHAR(4) NOT NULL,
  cci_encrypted TEXT,
  cci_last4 VARCHAR(4),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ========================
-- TABLA: staff_rates (tarifas con versionado por vigencia)
-- ========================
CREATE TABLE staff_rates (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  staff_id UUID NOT NULL REFERENCES staff(id) ON DELETE CASCADE,
  hourly_rate DECIMAL(10, 2) NOT NULL DEFAULT 0,
  shift_rate DECIMAL(10, 2) NOT NULL DEFAULT 0,
  sunday_surcharge_percent DECIMAL(5, 2) NOT NULL DEFAULT 0,
  effective_from DATE NOT NULL DEFAULT CURRENT_DATE,
  effective_until DATE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  created_by UUID REFERENCES admins(id)
);

CREATE INDEX idx_staff_rates_current ON staff_rates(staff_id, effective_from)
  WHERE effective_until IS NULL;

-- ========================
-- TABLA: service_categories (Categorías de Servicio)
-- ========================
CREATE TABLE service_categories (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  name VARCHAR(255) NOT NULL,
  is_active BOOLEAN NOT NULL DEFAULT true,
  sort_order INT NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at TIMESTAMPTZ
);

-- ========================
-- TABLA: services (Servicios, hijos de Categoría)
-- ========================
CREATE TABLE services (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  category_id UUID NOT NULL REFERENCES service_categories(id),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  name VARCHAR(255) NOT NULL,
  is_active BOOLEAN NOT NULL DEFAULT true,
  sort_order INT NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at TIMESTAMPTZ
);

-- ========================
-- TABLA: service_types (Tipos de Servicio — procedimientos concretos)
-- ========================
CREATE TABLE service_types (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  service_id UUID NOT NULL REFERENCES services(id),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  name VARCHAR(255) NOT NULL,
  description TEXT,
  price DECIMAL(10, 2),
  profession profession NOT NULL,
  level service_level NOT NULL,
  sunday_surcharge_percent DECIMAL(5, 2) NOT NULL DEFAULT 0,
  requires_material BOOLEAN NOT NULL DEFAULT false,
  requires_substance BOOLEAN NOT NULL DEFAULT false,
  is_active BOOLEAN NOT NULL DEFAULT true,
  sort_order INT NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at TIMESTAMPTZ
);

CREATE INDEX idx_service_types_service ON service_types(service_id) WHERE deleted_at IS NULL;

-- ========================
-- TABLA: substances (Sustancias / insumos clínicos)
-- ========================
CREATE TABLE substances (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  name VARCHAR(255) NOT NULL,
  price_per_application DECIMAL(10, 2) NOT NULL DEFAULT 0,
  stock_quantity INT NOT NULL DEFAULT 0,
  stock_minimum_alert INT NOT NULL DEFAULT 0,
  is_active BOOLEAN NOT NULL DEFAULT true,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at TIMESTAMPTZ
);

-- ========================
-- TABLA: materials (Materiales)
-- ========================
CREATE TABLE materials (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  name VARCHAR(255) NOT NULL,
  variant VARCHAR(100),
  stock_quantity INT NOT NULL DEFAULT 0,
  stock_minimum_alert INT NOT NULL DEFAULT 0,
  is_active BOOLEAN NOT NULL DEFAULT true,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at TIMESTAMPTZ
);

-- ========================
-- TABLA: service_type_materials (N:N Tipo de Servicio ↔ Material)
-- ========================
CREATE TABLE service_type_materials (
  service_type_id UUID NOT NULL REFERENCES service_types(id) ON DELETE CASCADE,
  material_id UUID NOT NULL REFERENCES materials(id) ON DELETE CASCADE,
  quantity_required INT NOT NULL DEFAULT 1,
  PRIMARY KEY (service_type_id, material_id)
);

-- ========================
-- TABLA: service_type_substances (N:N Tipo de Servicio ↔ Sustancia)
-- ========================
CREATE TABLE service_type_substances (
  service_type_id UUID NOT NULL REFERENCES service_types(id) ON DELETE CASCADE,
  substance_id UUID NOT NULL REFERENCES substances(id) ON DELETE CASCADE,
  quantity_required INT NOT NULL DEFAULT 1,
  PRIMARY KEY (service_type_id, substance_id)
);

-- ========================
-- TABLA: staff_procedure_rates (tarifa por procedimiento/tipo de servicio)
-- ========================
CREATE TABLE staff_procedure_rates (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  staff_id UUID NOT NULL REFERENCES staff(id) ON DELETE CASCADE,
  service_type_id UUID NOT NULL REFERENCES service_types(id),
  rate DECIMAL(10, 2) NOT NULL DEFAULT 0,
  effective_from DATE NOT NULL DEFAULT CURRENT_DATE,
  effective_until DATE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(staff_id, service_type_id, effective_from)
);

-- ========================
-- TABLA: holidays (Feriados UNIFICADOS - corrige Bug #7)
-- ========================
CREATE TABLE holidays (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  date DATE NOT NULL,
  name VARCHAR(255) NOT NULL,
  percentage_client DECIMAL(5, 2) NOT NULL DEFAULT 0,
  percentage_staff DECIMAL(5, 2) NOT NULL DEFAULT 0,
  shift shift_type NOT NULL,
  is_active BOOLEAN NOT NULL DEFAULT true,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  created_by UUID REFERENCES admins(id),
  UNIQUE(organization_id, date, shift)
);

CREATE INDEX idx_holidays_date ON holidays(organization_id, date) WHERE is_active = true;

-- ========================
-- TABLA: staff_shifts (Jornadas / Disponibilidad del personal)
-- ========================
CREATE TABLE staff_shifts (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  staff_id UUID NOT NULL REFERENCES staff(id) ON DELETE CASCADE,
  client_id UUID REFERENCES clients(id),
  date DATE NOT NULL,
  shift shift_type NOT NULL,
  -- Si esta jornada fue generada automáticamente al asignar personal a una cita
  -- (Órdenes de Servicio), en vez de creada manualmente desde Personal → Jornadas.
  appointment_id UUID REFERENCES appointments(id) ON DELETE SET NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(staff_id, date, shift)
);

CREATE UNIQUE INDEX idx_staff_shifts_appointment ON staff_shifts(appointment_id)
  WHERE appointment_id IS NOT NULL;

CREATE INDEX idx_staff_shifts_date ON staff_shifts(staff_id, date);
CREATE INDEX idx_staff_shifts_client ON staff_shifts(client_id, date);

-- ========================
-- TABLA: staff_availability (Horarios — disponibilidad declarada por el colaborador)
-- Distinto de staff_shifts: aquí no hay client_id, es la disponibilidad general
-- que el propio trabajador declara para el mes, no una asignación del backoffice.
-- ========================
CREATE TABLE staff_availability (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  staff_id UUID NOT NULL REFERENCES staff(id) ON DELETE CASCADE,
  date DATE NOT NULL,
  shift shift_type NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(staff_id, date)
);

CREATE INDEX idx_staff_availability_staff ON staff_availability(staff_id, date);

-- ========================
-- TABLA: service_orders (Órdenes de Servicio — núcleo del negocio)
-- ========================
CREATE TABLE service_orders (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  order_number SERIAL,
  client_id UUID NOT NULL REFERENCES clients(id),
  patient_id UUID NOT NULL REFERENCES patients(id),
  -- Servicio solicitado
  service_category_id UUID REFERENCES service_categories(id),
  service_id UUID REFERENCES services(id),
  service_type_id UUID REFERENCES service_types(id),
  level service_level,
  -- Estado y financieros
  status order_status NOT NULL DEFAULT 'pendiente',
  total DECIMAL(10, 2) NOT NULL DEFAULT 0,
  voucher_type voucher_type,
  -- Ubicación de atención (puede diferir de la del cliente)
  address TEXT NOT NULL,
  address_reference TEXT,
  latitude DECIMAL(10, 8),
  longitude DECIMAL(11, 8),
  -- Metadata
  origin origin NOT NULL DEFAULT 'app',
  notes TEXT,
  cancelled_reason TEXT,
  cancelled_at TIMESTAMPTZ,
  cancelled_by UUID REFERENCES admins(id),
  -- Auditoría
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at TIMESTAMPTZ,
  created_by UUID REFERENCES admins(id)
);

CREATE INDEX idx_orders_org_status ON service_orders(organization_id, status) WHERE deleted_at IS NULL;
CREATE INDEX idx_orders_client ON service_orders(client_id) WHERE deleted_at IS NULL;
CREATE INDEX idx_orders_patient ON service_orders(patient_id) WHERE deleted_at IS NULL;
CREATE INDEX idx_orders_created ON service_orders(created_at DESC) WHERE deleted_at IS NULL;

-- ========================
-- TABLA: order_status_history (auditoría de cambios de estado)
-- ========================
CREATE TABLE order_status_history (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  order_id UUID NOT NULL REFERENCES service_orders(id) ON DELETE CASCADE,
  previous_status order_status,
  new_status order_status NOT NULL,
  changed_by UUID REFERENCES admins(id),
  reason TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_order_history ON order_status_history(order_id, created_at);

-- ========================
-- TABLA: appointments (Citas generadas por Orden)
-- ========================
CREATE TABLE appointments (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  order_id UUID NOT NULL REFERENCES service_orders(id) ON DELETE CASCADE,
  staff_id UUID REFERENCES staff(id),
  service_type_id UUID REFERENCES service_types(id),
  -- Programación
  scheduled_at TIMESTAMPTZ NOT NULL,
  price DECIMAL(10, 2) NOT NULL DEFAULT 0,
  status appointment_status NOT NULL DEFAULT 'pendiente',
  -- Check-in/check-out del personal
  check_in_at TIMESTAMPTZ,
  check_out_at TIMESTAMPTZ,
  -- Calificación del paciente
  rating INT CHECK (rating >= 1 AND rating <= 5),
  rating_comment TEXT,
  -- Auditoría
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_appointments_order ON appointments(order_id);
CREATE INDEX idx_appointments_staff ON appointments(staff_id, scheduled_at);
CREATE INDEX idx_appointments_date ON appointments(scheduled_at);

-- ========================
-- TABLA: payroll_periods (Planilla — períodos de nómina)
-- ========================
CREATE TABLE payroll_periods (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  year INT NOT NULL,
  month INT NOT NULL CHECK (month >= 1 AND month <= 12),
  is_closed BOOLEAN NOT NULL DEFAULT false,
  closed_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(organization_id, year, month)
);

-- ========================
-- TABLA: payroll_entries (líneas de Planilla por trabajador)
-- ========================
CREATE TABLE payroll_entries (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  period_id UUID NOT NULL REFERENCES payroll_periods(id),
  staff_id UUID NOT NULL REFERENCES staff(id),
  -- Desglose (calculado)
  total_shifts INT NOT NULL DEFAULT 0,
  sunday_shifts INT NOT NULL DEFAULT 0,
  holiday_shifts INT NOT NULL DEFAULT 0,
  procedures_count INT NOT NULL DEFAULT 0,
  extra_shifts INT NOT NULL DEFAULT 0,
  discount_shifts INT NOT NULL DEFAULT 0,
  -- Montos
  gross_amount DECIMAL(10, 2) NOT NULL DEFAULT 0,
  deductions DECIMAL(10, 2) NOT NULL DEFAULT 0,
  net_amount DECIMAL(10, 2) NOT NULL DEFAULT 0,
  -- Auditoría
  calculated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(period_id, staff_id)
);

-- ========================
-- TABLA: notifications
-- ========================
CREATE TABLE notifications (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  title VARCHAR(255) NOT NULL,
  message TEXT NOT NULL,
  -- Clasificación
  origin notification_origin NOT NULL DEFAULT 'sistema',
  audience notification_audience,
  event_type notification_event_type,
  -- Referencia al objeto que generó la notificación (si aplica)
  related_order_id UUID REFERENCES service_orders(id),
  -- Auditoría
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  created_by UUID REFERENCES admins(id)
);

CREATE INDEX idx_notifications_org_date ON notifications(organization_id, created_at DESC);
CREATE INDEX idx_notifications_event ON notifications(event_type) WHERE event_type IS NOT NULL;

-- ========================
-- TABLA: notification_recipients (a quién se envió)
-- ========================
CREATE TABLE notification_recipients (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  notification_id UUID NOT NULL REFERENCES notifications(id) ON DELETE CASCADE,
  -- Puede ser staff o client
  staff_id UUID REFERENCES staff(id),
  client_id UUID REFERENCES clients(id),
  -- Estado de entrega
  is_read BOOLEAN NOT NULL DEFAULT false,
  read_at TIMESTAMPTZ,
  push_sent BOOLEAN NOT NULL DEFAULT false,
  push_sent_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CHECK (staff_id IS NOT NULL OR client_id IS NOT NULL)
);

CREATE INDEX idx_notif_recipients_staff ON notification_recipients(staff_id, is_read)
  WHERE staff_id IS NOT NULL;
CREATE INDEX idx_notif_recipients_client ON notification_recipients(client_id, is_read)
  WHERE client_id IS NOT NULL;

-- ========================
-- TABLA: banners (sitio web público)
-- ========================
CREATE TABLE banners (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  image_url TEXT NOT NULL,
  title VARCHAR(255),
  link_url TEXT,
  is_active BOOLEAN NOT NULL DEFAULT true,
  sort_order INT NOT NULL DEFAULT 0,
  audience banner_audience NOT NULL DEFAULT 'web',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at TIMESTAMPTZ
);

-- ========================
-- TABLA: stories (Historias del sitio web)
-- ========================
CREATE TABLE stories (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  image_url TEXT NOT NULL,
  description TEXT NOT NULL,
  is_active BOOLEAN NOT NULL DEFAULT true,
  sort_order INT NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at TIMESTAMPTZ
);

-- ========================
-- TABLA: web_services (Nuestros Servicios — contenido web, NO el catálogo de negocio)
-- ========================
CREATE TABLE web_services (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  title VARCHAR(255) NOT NULL,
  description TEXT NOT NULL,
  image_url TEXT,
  is_active BOOLEAN NOT NULL DEFAULT true,
  sort_order INT NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at TIMESTAMPTZ
);

-- ========================
-- TABLA: testimonials
-- ========================
CREATE TABLE testimonials (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  name VARCHAR(200) NOT NULL,
  position VARCHAR(200),
  company VARCHAR(200),
  content TEXT NOT NULL,
  image_url TEXT,
  is_active BOOLEAN NOT NULL DEFAULT true,
  sort_order INT NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at TIMESTAMPTZ
);

-- ========================
-- TABLA: contact_leads (Formulario de contacto)
-- ========================
CREATE TABLE contact_leads (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  name VARCHAR(200) NOT NULL,
  phone VARCHAR(20) NOT NULL,
  email VARCHAR(255),
  message TEXT NOT NULL,
  status contact_lead_status NOT NULL DEFAULT 'nuevo',
  -- Deduplicación
  fingerprint VARCHAR(64),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Índice para deduplicación (mismo nombre+teléfono en ventana de 5 min)
CREATE INDEX idx_contact_leads_dedup ON contact_leads(fingerprint, created_at);

-- ========================
-- TABLA: legal_documents (Términos y Condiciones — versionado, corrige S-19)
-- ========================
CREATE TABLE legal_documents (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  document_type VARCHAR(50) NOT NULL DEFAULT 'terms_and_conditions',
  UNIQUE(organization_id, document_type)
);

CREATE TABLE legal_document_versions (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  document_id UUID NOT NULL REFERENCES legal_documents(id) ON DELETE CASCADE,
  content TEXT NOT NULL,
  version_number INT NOT NULL,
  is_published BOOLEAN NOT NULL DEFAULT false,
  published_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  created_by UUID REFERENCES admins(id),
  UNIQUE(document_id, version_number)
);

CREATE INDEX idx_legal_versions_published ON legal_document_versions(document_id, is_published)
  WHERE is_published = true;

-- ========================
-- TABLA: site_settings (Configuración general del sitio — clave-valor)
-- ========================
CREATE TABLE site_settings (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  key VARCHAR(100) NOT NULL,
  value TEXT NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_by UUID REFERENCES admins(id),
  UNIQUE(organization_id, key)
);

-- Seed de configuración por defecto
INSERT INTO site_settings (organization_id, key, value) VALUES
  ('00000000-0000-0000-0000-000000000001', 'contact_phones', '01 304 3018 / +51 973 157 751');

-- ========================
-- TABLA: audit_log (trazabilidad - sección 7 de la definición técnica)
-- ========================
CREATE TABLE audit_log (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID NOT NULL REFERENCES organizations(id),
  admin_id UUID REFERENCES admins(id),
  action VARCHAR(50) NOT NULL,
  entity_type VARCHAR(50) NOT NULL,
  entity_id UUID,
  old_values JSONB,
  new_values JSONB,
  ip_address INET,
  user_agent TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_audit_log_entity ON audit_log(entity_type, entity_id);
CREATE INDEX idx_audit_log_admin ON audit_log(admin_id, created_at DESC);
CREATE INDEX idx_audit_log_date ON audit_log(organization_id, created_at DESC);

-- ========================
-- TABLA: refresh_tokens (sesiones activas)
-- ========================
CREATE TABLE refresh_tokens (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  admin_id UUID REFERENCES admins(id) ON DELETE CASCADE,
  staff_id UUID REFERENCES staff(id) ON DELETE CASCADE,
  client_id UUID REFERENCES clients(id) ON DELETE CASCADE,
  token_hash VARCHAR(255) NOT NULL UNIQUE,
  expires_at TIMESTAMPTZ NOT NULL,
  revoked_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  ip_address INET,
  user_agent TEXT,
  CHECK (
    (admin_id IS NOT NULL AND staff_id IS NULL AND client_id IS NULL) OR
    (admin_id IS NULL AND staff_id IS NOT NULL AND client_id IS NULL) OR
    (admin_id IS NULL AND staff_id IS NULL AND client_id IS NOT NULL)
  )
);

CREATE INDEX idx_refresh_tokens_admin ON refresh_tokens(admin_id) WHERE revoked_at IS NULL;
CREATE INDEX idx_refresh_tokens_expiry ON refresh_tokens(expires_at) WHERE revoked_at IS NULL;

-- ========================
-- TABLA: inventory_movements (control de stock básico)
-- ========================
CREATE TABLE inventory_movements (
  id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
  organization_id UUID NOT NULL REFERENCES organizations(id) DEFAULT '00000000-0000-0000-0000-000000000001',
  -- Puede ser material o sustancia
  material_id UUID REFERENCES materials(id),
  substance_id UUID REFERENCES substances(id),
  -- Movimiento
  quantity INT NOT NULL,
  movement_type VARCHAR(20) NOT NULL CHECK (movement_type IN ('entrada', 'salida', 'ajuste')),
  reason TEXT,
  -- Referencia a cita si es por consumo de servicio
  appointment_id UUID REFERENCES appointments(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  created_by UUID REFERENCES admins(id),
  CHECK (material_id IS NOT NULL OR substance_id IS NOT NULL)
);

CREATE INDEX idx_inventory_material ON inventory_movements(material_id, created_at DESC)
  WHERE material_id IS NOT NULL;
CREATE INDEX idx_inventory_substance ON inventory_movements(substance_id, created_at DESC)
  WHERE substance_id IS NOT NULL;

-- ========================
-- FUNCIÓN: updated_at trigger automático
-- ========================
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
  NEW.updated_at = now();
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- Aplicar trigger a todas las tablas con updated_at
DO $$
DECLARE
  t TEXT;
BEGIN
  FOR t IN
    SELECT table_name FROM information_schema.columns
    WHERE column_name = 'updated_at'
      AND table_schema = 'public'
      AND table_name NOT IN ('audit_log')
    GROUP BY table_name
  LOOP
    EXECUTE format('
      CREATE TRIGGER set_updated_at
      BEFORE UPDATE ON %I
      FOR EACH ROW
      EXECUTE FUNCTION update_updated_at_column()', t);
  END LOOP;
END;
$$;

-- ========================
-- COMENTARIOS DE DOCUMENTACIÓN
-- ========================
COMMENT ON TABLE organizations IS 'Multi-tenant: cada empresa que use el sistema tiene un registro aquí';
COMMENT ON TABLE admins IS 'Usuarios del backoffice administrativo';
COMMENT ON TABLE clients IS 'Clientes que solicitan servicios (Empresa o Persona Natural)';
COMMENT ON TABLE patients IS 'Pacientes que reciben el servicio (siempre separado del Cliente)';
COMMENT ON TABLE staff IS 'Personal de enfermería/técnico que ejecuta servicios';
COMMENT ON TABLE staff_bank_accounts IS 'Datos bancarios cifrados del personal (solo últimos 4 visibles)';
COMMENT ON TABLE service_orders IS 'Núcleo del negocio: pedidos de servicio de enfermería a domicilio';
COMMENT ON TABLE appointments IS 'Citas individuales generadas por cada Orden de Servicio';
COMMENT ON TABLE holidays IS 'Feriados UNIFICADOS (antes eran dos tablas separadas: Jornadas y Servicios)';
COMMENT ON TABLE legal_document_versions IS 'Cada "Guardar" crea una versión nueva, nunca sobrescribe';
COMMENT ON TABLE audit_log IS 'Registro de quién cambió qué y cuándo, para entidades sensibles';
COMMENT ON TABLE inventory_movements IS 'Control de stock básico: entradas, salidas y ajustes';
